"""Map common caller terms to the categories and vocabulary of the imported pages."""

import re

PRODUCTS = {
    'fixed_deposit': (
        r'fixed deposit|\bdeposits?\b|ස්ථාවර තැන්ප|තැන්පතු|ෆික්ස්|ඩිපොසිට්|එෆ්\s*ඩී|\bfd\b',
        'fixed_deposits',
    ),
    'auto_loan': (r'auto loans?|ඔටෝ ලෝන්|වාහනේ තියලා|වාහනය ඇප|ඇපයට තිය|refinanc|කාර් එකට ණය', 'auto_loans'),
    'leasing': (
        r'\bleas(?:e|es|ing)?\b|ලීසි|ලීසින්|ලීස්|ලීසී|වාහනයක් ගන්න|equipment finance|රීකන්ඩිෂන්|ලොරියක් ගන්න',
        'finance_leasing',
    ),
}


def product_for(text, previous='general'):
    text = re.sub(r'capital leasing|කැපිටල් ලීසිං', '', text, flags=re.IGNORECASE)
    return next(
        (key for key, (pattern, _) in PRODUCTS.items() if re.search(pattern, text, re.IGNORECASE)),
        previous,
    )


def topic(query):
    """Only known intents get a second retrieval path independent of vector score."""
    q = query.lower().replace('\u200d', '')
    product = product_for(q)
    categories = [PRODUCTS[product][1]] if product in PRODUCTS else []
    terms = []
    if re.search(r'ශාඛා|බ්රාන්ච්|branch|ලිපින|address|location|head office|ප්රධාන කාර්යාල', q):
        categories = ['branch_locations']
        for pattern, name in (
            ('කොළඹ|කොලඹ|colombo', 'colombo'),
            ('අනුරාධපුර|anuradhapura', 'anuradhapura'),
            ('මහනුවර|නුවර|kandy', 'kandy'),
            ('ගාල්ල|galle', 'galle'),
            ('head office|ප්රධාන කාර්යාල', 'head office'),
        ):
            if re.search(pattern, q):
                terms.append(name)
        terms.extend(re.findall(r'\b[a-z]{4,}\b', q)[:8])
    elif re.search(r'දුරකථන|ෆෝන්|අමතන්න|කතා කරන්න පුළුවන්|contact|phone|hotline|telephone|email|ඊමේල්', q):
        categories = ['contact_details', 'company', 'branch_locations']
        terms = ['email', '@'] if re.search('email|ඊමේල්', q) else ['phone number', 'hotline', '+94']
    elif re.search(r'office hours|working hours|opening hours|කීයට|විවෘත|වැඩ කරන වෙලා', q):
        categories = ['company', 'branch_locations']
        terms = ['working hours', 'opening hours']
    elif re.search(r'සමාගම|ආයතන|සේවා|company|services|products|about us|මොනවද කරන්නේ', q):
        categories = ['company']
        terms = [
            'who we are',
            'financial services',
            'finance leasing',
            'auto loan',
            'fixed deposit',
            'our services',
        ]
    elif re.search(r'ලියකියවිලි|ලේඛන|documents?|requirements?|අවශ්ය|මොනවද ඕන', q):
        categories.append('required_documents')
        terms = ['required', 'document', 'application', 'eligib', 'income']
    elif re.search(r'පොලී|පොලිය|පොළි|ගාස්තු|interest|rates?|fees?|penalty', q):
        terms = ['interest', 'rate', 'fee', '%']
    elif re.search(r'අවම|minimum|කාල සීමා|duration|period', q):
        terms = ['minimum', 'period', 'duration', 'tenure']
    elif product == 'leasing':
        terms = ['vehicles', 'commercial', 'equipment', 'reconditioned']
    elif product == 'auto_loan':
        terms = ['vehicle', 'working capital', 'refinance']
    elif product == 'fixed_deposit':
        terms = ['savings', 'investment', 'benefit']
    elif re.search(r'\bloans?\b|ලෝන්|ණයක්|ණය පහසුකම්', q):
        categories = ['auto_loans']
        terms = ['vehicle', 'working capital', 'refinance']
    elif re.search(r'capital leasing|කැපිටල්', q):
        categories = ['company']
        terms = ['about', 'services', 'leasing', 'loan', 'deposit']
    return categories, list(dict.fromkeys(terms))
