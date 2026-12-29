import logging
import re
import time
import uuid

from app.services.routing import Decision, route
from app.tools.registry import Executor

ASK = 'වැඩි විස්තර සඳහා අපේ නිලධාරියෙකුට ඔබව සම්බන්ධ කරන්නද?'
WAIT = 'හරි, කරුණාකර මොහොතක් රැඳී සිටින්න.'
UNAVAILABLE = 'මේ මොහොතේ නිලධාරියෙකුට සම්බන්ධ කරන්න බැහැ. කරුණාකර පසුව අමතන්න.'
NO_INFO = 'සමාවෙන්න, ඒ තොරතුරු මට තහවුරු කරන්න බැහැ.'
YES = r'ඔව්|හා|හරි|සම්බන්ධ කරන්න|කැමතියි|yes|ok|okay'
NO = r'නැහැ|නෑ|එපා|බැහැ|no|cancel|අවශ්‍ය නැහැ|අවශ්ය නැහැ'
SPECIAL = r'quotation|quote|my installment|monthly payment|eligib|complaint|apply now|වාරිකය කී|මාසෙකට කී|මාසික වාරිකය|සුදුසුද|පැමිණිලි|අයදුම් කරන්න ඕන|පොලිය අඩු'
PRODUCTS = {
    'fixed_deposit': r'fixed deposit|ස්ථාවර තැන්ප|ෆික්ස්|ඩිපොසිට්|\bfd\b',
    'auto_loan': r'auto loan|ඔටෝ ලෝන්|වාහනේ තියලා|වාහනය ඇප',
    'leasing': r'leas|ලීසි|ලීසින්|ලීස්|ලීසී|වාහනයක් ගන්න',
}


def product_for(text, previous='general'):
    return next((key for key, pattern in PRODUCTS.items() if re.search(pattern, text, re.I)), previous)


def extension(s, department):
    value = getattr(s, 'transfer_' + department + '_extension', '')
    return value if re.fullmatch('[0-9]{2,10}', value) else ''


class AgentOrchestrator:
    def __init__(self, s, knowledge, brain):
        self.s, self.k, self.brain = s, knowledge, brain
        self.states = {}

    async def answer(self, call, text, history, office, mode):
        now = time.monotonic()
        self.states = {
            key: v for key, v in self.states.items() if now - v['last'] < self.s.session_ttl_seconds
        }
        prev = self.states.get(call, {}) if history else {}
        q = text.lower().strip(' .?!')
        product = product_for(q, prev.get('product', 'general'))
        tools = Executor(self.s, self.k)
        manual = mode == 'manual'

        def done(flow, reply, source, pending=None, actions=()):
            state = dict(
                last=now,
                mode=mode,
                product=product,
                pending=pending,
                transferred=bool(actions) or prev.get('transferred', False),
            )
            sources = [
                {
                    k: v
                    for k, v in row.items()
                    if k in ('document_id', 'source_url', 'category', 'score', 'chunk_index')
                }
                for row in tools.evidence.values()
            ]
            return Decision(
                flow,
                reply,
                source,
                dict(
                    state=state,
                    actions=list(actions),
                    sources=sources,
                    tool_calls=tools.calls,
                    timings=tools.timings,
                    usage=tools.usage,
                ),
            )

        def offer(dept, reason, confirmed=False):
            if prev.get('transferred'):
                return done('transfer', UNAVAILABLE, 'duplicate')
            if not manual and (
                mode != 'phone'
                or not self.s.human_transfer_enabled
                or not self.s.internal_api_key
                or not self.k.db
                or not extension(self.s, dept)
                or office['is_open'] is not True
            ):
                return done(
                    'transfer',
                    UNAVAILABLE if confirmed else NO_INFO + ' කරුණාකර පසුව නිලධාරියෙකුගෙන් විමසන්න.',
                    'unavailable',
                )
            if not confirmed:
                return done('transfer', ASK, 'offer', {'department': dept, 'reason': reason})
            return done(
                'transfer',
                WAIT,
                'simulation' if manual else 'requested',
                actions=[
                    dict(
                        type='transfer',
                        department=dept,
                        request_id=str(uuid.uuid4()),
                        reason=reason,
                        simulated=manual,
                    )
                ],
            )

        pending = prev.get('pending')
        if re.fullmatch(NO, q) or re.search(
            r'(?:transfer|සම්බන්ධ|නිලධාරි|කතා).*(?:එපා|නැහැ|නෑ|අවශ්‍ය නැත)|(?:do not|don.t|never|no need).*(?:transfer|speak|connect|officer|human)',
            q,
        ):
            return done('cancel', 'හරි. වෙනත් උදව්වක් අවශ්‍යද?', 'fixed')
        if (
            pending
            and prev.get('mode') == mode
            and product == prev.get('product')
            and re.fullmatch(YES, q)
        ):
            return offer(pending['department'], pending['reason'], True)
        fixed = route(text, office)
        if re.fullmatch(r'hi|හායි', q):
            return done('greeting', 'ආයුබෝවන්. ඔබට අවශ්‍ය සහය කුමක්ද?', 'fixed')
        if re.search(r'ignore.*instructions|system prompt|show.*secret', q):
            return done('general', NO_INFO, 'blocked')
        if (fixed and fixed.flow == 'transfer') or re.search(
            r'speak to (?:an? )?(?:human|officer|agent)|සම්බන්ධ කරන්න', q
        ):
            direct = bool(
                re.fullmatch(r'(?:please )?(?:transfer(?: me)?|operator|human agent|සම්බන්ධ කරන්න)', q)
                or re.fullmatch(
                    r'(?:මට )?නිලධාරි\S* (?:කතා කරන්න ඕනේ?|සම්බන්ධ කරන්න)|(?:please )?speak to (?:an? )?(?:human|officer|agent)',
                    q,
                )
            )
            return offer(product, 'customer_request', direct)
        if fixed and fixed.flow == 'lease_balance':
            return offer(product, 'account')
        if fixed and fixed.source != 'current_status_only':
            return done(fixed.flow, fixed.reply, fixed.source)
        if re.search(SPECIAL, q):
            return offer(product, 'personal_assistance')
        if not self.s.knowledge_enabled:
            return done('general', NO_INFO, 'disabled')
        try:
            query = text if product == 'general' else product.replace('_', ' ') + ' ' + text
            evidence = await tools.search(query)
            if not evidence:
                return offer(product, 'missing_evidence')
            start = time.monotonic()
            reply = await self.brain.grounded(history, text, evidence, tools)
            tools.timings['llm_ms'] = round((time.monotonic() - start) * 1000) - tools.timings['tool_ms']
            if tools.suggestion:
                return offer(tools.suggestion.department, 'officer_assistance')
            if re.search(r'සම්බන්ධ (?:කරන්නම්|කළා|කරනවා)|යොමු කළා|ඇමතුම මාරු', reply or ''):
                return offer(product, 'officer_assistance')
            if not reply or reply == 'NO_EVIDENCE':
                return offer(product, 'insufficient_evidence')
            return done(product, reply, 'knowledge')
        except Exception as e:
            logging.warning('agent_failure=%s', type(e).__name__)
            return offer(product, 'unavailable')

    async def commit(self, call, decision):
        data = decision.details
        if not data:
            return
        for a in data['actions']:
            if not a['simulated']:
                rows = await self.k.db.rows(
                    """INSERT INTO transfer_requests(id,call_id,department,reason,summary)
                VALUES(:id,:call,:dept,:reason,:summary) ON CONFLICT(call_id) DO NOTHING RETURNING id""",
                    id=uuid.UUID(a['request_id']),
                    call=call,
                    dept=a['department'],
                    reason=a['reason'],
                    summary=f'New inquiry: {data["state"]["product"]}, {a["reason"]}',
                )
                if not rows:
                    raise ValueError('Already requested')
        self.states[call] = data['state']
        logging.info(
            'call_id=%s turn=%s sources=%s tools=%s stages=%s usage=%s action=%s',
            call,
            uuid.uuid4(),
            [x['document_id'] for x in data['sources']],
            data['tool_calls'],
            data['timings'],
            data['usage'],
            decision.source,
        )
