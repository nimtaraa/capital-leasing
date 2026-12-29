"""Rules shared by manual text checks and phone transcripts."""
import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Decision:
    flow: str
    reply: str
    source: str
    details: dict | None = None


def route(text: str, office: dict) -> Decision | None:
    query = unicodedata.normalize('NFC', text).lower().replace('\u200d', '').strip(' .?!')
    if re.fullmatch(r'ආයුබෝවන්|හලෝ|හෙලෝ|hello|hi', query):
        return Decision('greeting', 'ආයුබෝවන්. ඔබට අවශ්‍ය සහය කුමක්ද?', 'fixed')
    if re.fullmatch(r'(?:බොහොම )?ස්තූතියි|සුබ දවසක්|ඇති එච්චරයි|bye|goodbye', query):
        return Decision('goodbye', 'ස්තූතියි. ඔබට සුබ දවසක් වේවා!', 'fixed')
    if re.search(r'නිලධාරි|නිලධාරී|කෙනෙක්ට කතා|මනුස්සයෙක්|human agent|operator|transfer', query):
        return Decision('transfer', 'සමාවෙන්න. මේ මොහොතේ නිලධාරියෙකුට ඇමතුම යොමු කරන්න බැහැ.', 'unavailable')
    if re.search(r'ශේෂ|ඉතිරි මුදල|ගෙවන්න තියෙන මුදල|තව කීයක් ගෙවන්න|balance', query):
        return Decision('lease_balance', 'මෙම සේවාවෙන් ගිණුමේ ශේෂය පරීක්ෂා කරන්න බැහැ. කරුණාකර නිලධාරියෙකුගෙන් විමසන්න.', 'unavailable')
    office_topic = re.search(r'කාර්යාල|ඔෆිස්|ඔෆීස්|ශාඛා|බ්‍රාන්ච්|office|branch', query)
    if office_topic and re.search(r'ඇරල|ඇරිය|විවෘත|වහල|වසා|වැඩ කරන වෙලා|open|closed|office hours', query):
        current = re.search(r'දැන්|මේ වෙලාවේ|now|currently', query)
        other_time = re.search(r'හෙට|ඊයේ|කීයට|කවදා|කීයේ|වෙලාව|සෙනසුරාදා|ඉරිදා|tomorrow|when|hours|what time|\d', query)
        if other_time or (not current and re.search(r'අද|today', query)):
            return Decision('office_status', 'මට පරීක්ෂා කළ හැක්කේ මේ මොහොතේ කාර්යාලය විවෘතද කියලා පමණයි.', 'current_status_only')
        if office['is_open'] is None:
            return Decision('office_status', 'සමාවෙන්න. කාර්යාලය දැන් විවෘතද කියලා මට තහවුරු කරන්න බැහැ.', 'hours_unconfigured')
        reply = 'කාර්යාලය දැන් විවෘතයි.' if office['is_open'] else 'කාර්යාලය දැන් වසා තිබෙනවා.'
        return Decision('office_status', reply, 'office_schedule')
    return None
