import logging
import re
import time
import uuid

from app.knowledge.topics import product_for
from app.services.routing import Decision, route
from app.tools.registry import Executor

ASK = 'වැඩි විස්තර සඳහා අපේ නිලධාරියෙකුට ඔබව සම්බන්ධ කරන්නද?'
WAIT = 'හරි, කරුණාකර මොහොතක් රැඳී සිටින්න.'
UNAVAILABLE = 'මේ මොහොතේ නිලධාරියෙකුට සම්බන්ධ කරන්න බැහැ. කරුණාකර පසුව අමතන්න.'
NO_INFO = 'සමාවෙන්න, ඒ තොරතුරු මට තහවුරු කරන්න බැහැ.'
CLARIFY = 'ඔබට දැනගන්න අවශ්‍ය කුමන සේවාව ගැනද?'
TRY_AGAIN = 'සමාවෙන්න, මේ මොහොතේ තොරතුරු පරීක්ෂා කරන්න බැහැ. කරුණාකර නැවත උත්සාහ කරන්න.'
YES = r'ඔව්|හා|හරි|සම්බන්ධ කරන්න|කැමතියි|yes|ok|okay'
NO = r'නැහැ|නෑ|එපා|බැහැ|no|cancel|අවශ්‍ය නැහැ|අවශ්ය නැහැ'
PERSONAL = (
    r'^(?:quotation|quote|complaint|apply now)$|(?:my|calculate my) (?:monthly )?(?:installment|payment)|'
    r'(?:give|send|get|need|want) (?:me )?(?:a )?(?:quotation|quote)|'
    r'(?:file|make|lodge) a complaint|am i eligible|මගේ.*වාරික|මම.*සුදුසුද|'
    r'මට.*(?:quotation|quote|complaint|පැමිණිල්ල).*(?:ඕන|කරන්න)|පොලිය අඩු කරලා'
)
HANDOFF = re.compile(r'සම්බන්ධ (?:කරන්නම්|කළා|කරනවා|කරන්නද)|යොමු (?:කළා|කරන්නද)|ඇමතුම මාරු')


def answer_only(reply):
    # A model may append an unsolicited handoff question after a useful answer.
    sentences = re.split(r'(?<=[.!?])\s*', (reply or '').strip())
    return ' '.join(s for s in sentences if s and not HANDOFF.search(s)).strip()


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
                    if k
                    in ('document_id', 'source_url', 'category', 'score', 'chunk_index', 'match')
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
        if re.search(
            r'\b(?:operator|human agent|transfer me|speak to (?:an? )?(?:human|officer|agent))\b|'
            r'^(?:please )?transfer$|සම්බන්ධ කරන්න|(?:නිලධාරි|නිලධාරී|කෙනෙක්ට|මනුස්සයෙක්).*කතා කරන්න',
            q,
        ):
            direct = bool(
                re.fullmatch(r'(?:please )?(?:transfer(?: me)?|operator|human agent|සම්බන්ධ කරන්න)', q)
                or re.fullmatch(
                    r'(?:මට )?නිලධාරි\S* (?:කතා කරන්න ඕනේ?|සම්බන්ධ කරන්න)|(?:please )?speak to (?:an? )?(?:human|officer|agent)',
                    q,
                )
            )
            return offer(product, 'customer_request', direct)
        if fixed and fixed.flow == 'lease_balance' and not re.search(r'minimum balance|අවම ශේෂ', q):
            return offer(product, 'account')
        if (
            fixed
            and fixed.flow not in ('transfer', 'lease_balance')
            and fixed.source != 'current_status_only'
        ):
            return done(fixed.flow, fixed.reply, fixed.source)
        if re.search(PERSONAL, q) and not re.search(
            r'^(?:how (?:do|can|to)|what (?:is the process|documents)|where)\b|කොහොමද|ක්‍රමය|විස්තර', q
        ):
            return offer(product, 'personal_assistance')
        if not self.s.knowledge_enabled:
            return done('general', NO_INFO, 'disabled')
        stage = 'retrieval'
        try:
            query = text
            if product != 'general' and product_for(q) == 'general':
                query = product.replace('_', ' ') + ' ' + text
            evidence = await tools.search(query)
            if not evidence:
                return done(
                    product, CLARIFY if product == 'general' else NO_INFO, 'missing_evidence'
                )
            stage = 'generation'
            start = time.monotonic()
            reply = answer_only(await self.brain.grounded(history, text, evidence, tools))
            tools.timings['llm_ms'] = (
                round((time.monotonic() - start) * 1000) - tools.timings['tool_ms']
            )
            if not reply or reply.startswith('NO_EVIDENCE'):
                return done(product, NO_INFO, 'insufficient_evidence')
            return done(product, reply, 'knowledge')
        except Exception as e:
            status = getattr(getattr(e, 'response', None), 'status_code', None)
            logging.warning(
                'agent_failure=%s stage=%s http_status=%s', type(e).__name__, stage, status
            )
            return done(product, TRY_AGAIN, stage + '_error')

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
