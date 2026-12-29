import asyncio
import ipaddress
import re
import socket
from collections import deque
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup
from defusedxml.ElementTree import fromstring

ROOT = 'https://www.capitalleasing.lk/'
SEEDS = [
    '',
    'finance-leases/',
    'auto-loan/',
    'fixed-deposits/',
    'locations/',
    'downloads/',
    'contact-us/',
    'wp-content/uploads/2025/10/Key-Fact-Document-2025-w-cover.pdf',
    'sitemap.xml',
]
BOT = 'CapitalKnowledge'


def normalize(base, link, domains):
    try:
        u = urlsplit(urljoin(base, link))
    except ValueError:
        return None
    if u.scheme != 'https' or u.netloc not in domains or u.query or '%' in u.path or '\\' in u.path:
        return None
    if re.search(r'wp-admin|wp-login|portal|login|account|private|/admin|/feed/|\.\.', u.path, re.I):
        return None
    if '.' in u.path.split('/')[-1] and not u.path.lower().endswith(('.pdf', '.html', '.xml')):
        return None
    return f'https://{u.netloc}{u.path or "/"}'


def extract(data, pdf):
    if pdf:
        import pymupdf

        pages = []
        with pymupdf.open(stream=data, filetype='pdf') as doc:
            if len(doc) > 120:
                raise ValueError('page cap')
            for i, page in enumerate(doc):
                body = page.get_text(sort=True).strip()
                if not body:
                    raise ValueError('image requires review')
                pages.append(f'# Page {i + 1}\n{body}')
        return 'Official PDF', '\n'.join(pages), []
    soup = BeautifulSoup(data, 'html.parser')
    links = [a['href'] for a in soup.select('a[href]')]
    title = soup.title.get_text(strip=True) if soup.title else 'Company'
    for el in soup.select(
        'nav,script,style,footer,header,form,aside,[hidden],.cookie,.menu,noscript,svg'
    ):
        el.decompose()
    body = soup.find('main') or soup
    for row in body.select('tr'):
        row.replace_with(
            '\n' + ' | '.join(c.get_text(' ', strip=True) for c in row.select('th,td')) + '\n'
        )
    for h in body.select('h1,h2,h3,h4,h5,h6'):
        h.replace_with('\n# ' + h.get_text(' ', strip=True) + '\n')
    lines = []
    for line in body.get_text('\n', strip=True).splitlines():
        line = ' '.join(line.split())
        if line and (not lines or lines[-1] != line):
            lines.append(line)
    sections = re.split(r'(?m)(?=^# )', '\n'.join(lines))
    return title, '\n'.join(dict.fromkeys(x.strip() for x in sections if x.strip())), links


async def download(client, url, delay):
    host = urlsplit(url).hostname
    ips = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not ips or any(not ipaddress.ip_address(i[4][0]).is_global for i in ips):
        raise ValueError('address')
    # Pin the validated destination while keeping TLS name validation.
    for attempt in range(3):
        await asyncio.sleep(delay * (attempt + 1))
        try:
            target = httpx.URL(url).copy_with(host=ips[attempt % len(ips)][4][0])
            async with client.stream(
                'GET',
                target,
                headers={'Host': host, 'User-Agent': BOT},
                extensions={'sni_hostname': host},
                follow_redirects=False,
                timeout=15,
            ) as r:
                if r.is_redirect:
                    return r.headers['location']
                if r.status_code == 404 and url.endswith('/robots.txt'):
                    return b''
                r.raise_for_status()
                data = bytearray()
                async for block in r.aiter_bytes(chunk_size=65536):
                    data.extend(block)
                    if len(data) > 12_000_000:
                        raise ValueError('size')
                return bytes(data)
        except httpx.HTTPError:
            if attempt == 2:
                raise


async def crawl(k):
    s = k.s
    domains = set(s.knowledge_allowed_domains.split(','))
    queue = deque((urljoin(ROOT, path), 0) for path in SEEDS)
    seen = set()
    robots = {}
    count = changed = 0
    failures = []
    async with httpx.AsyncClient(trust_env=False) as client:
        while queue and len(seen) < s.crawl_pages:
            url, depth = queue.popleft()
            if url in seen or not normalize(ROOT, url, domains):
                continue
            seen.add(url)
            try:
                host = urlsplit(url).hostname
                if host not in robots:
                    raw = await download(client, urljoin(url, '/robots.txt'), s.crawl_delay)
                    if isinstance(raw, str):
                        raise ValueError('robots redirect')
                    policy = RobotFileParser()
                    policy.parse(raw.decode('utf8', 'replace').splitlines())
                    robots[host] = policy
                    for site in policy.site_maps() or []:
                        if link := normalize(url, site, domains):
                            queue.append((link, 0))
                policy = robots[host]
                if not policy.can_fetch(BOT, url):
                    raise PermissionError()
                data = await download(client, url, max(s.crawl_delay, policy.crawl_delay(BOT) or 0))
                if isinstance(data, str):
                    link = normalize(url, data, domains)
                    if not link:
                        raise ValueError('redirect')
                    queue.appendleft((link, depth))
                    continue
                if url.endswith('.xml'):
                    links = [
                        n.text for n in fromstring(data).iter() if n.tag.endswith('}loc') and n.text
                    ]
                else:
                    pdf = data.startswith(b'%PDF')
                    if url.lower().endswith('.pdf') and not pdf:
                        raise ValueError('invalid PDF')
                    title, body, links = await asyncio.to_thread(extract, data, pdf)
                    if len(body) < 50:
                        raise ValueError('empty')
                    changed += await k.stage(url, title, body, pdf)
                    count += 1
                if depth < s.crawl_depth:
                    for href in links[:1000]:
                        if link := normalize(url, href, domains):
                            queue.append((link, depth + 1))
            except Exception as exc:
                failures.append({'url': url, 'error': type(exc).__name__})
    return len(seen | {x for x, _ in queue}), count, changed, failures
