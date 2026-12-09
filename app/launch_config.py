"""Public launch settings. Payments remain available in Stripe Sandbox only."""
import os
import re


def registration_open() -> bool:
    return os.getenv('OPERA_SIGNUPS_OPEN', '1' if deployment_mode() == 'demo' else '0') == '1'


def support_address() -> str:
    address = os.getenv('OPERA_SUPPORT_EMAIL', '').strip()
    if re.fullmatch(r'[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}', address):
        return address
    return ''


def deployment_mode():
    mode = os.getenv('OPERA_MODE', 'demo')
    if mode not in {'demo', 'prelaunch', 'commercial'}:
        raise RuntimeError('OPERA_MODE invalide')
    return mode


def data_partition():
    return 'demo' if deployment_mode() == 'demo' else 'customer'


def public_page_for_mode(page, mode, signups_open):
    if mode == 'demo':
        return page
    replacements = {
        ' Démonstration gratuite avec données fictives.': '',
        ' Découvrez la démonstration gratuite.': '',
        'Tarifs envisagés HT.': 'Tarifs HT.',
        ' Démonstration gratuite : aucun paiement réel.': '',
        'Pendant le pilote, les PDF sont limités': 'Les PDF sont limités',
        'Pendant le pilote, utilisez exclusivement des données fictives.': '',
        'N’y saisissez pas de données réelles ou confidentielles pendant le pilote.': 'Évitez de transmettre des données confidentielles à l’assistant externe.',
        '<span class="pill valid">Mode test</span>': '',
        'Exemple fictif de tableau de bord': 'Aperçu de tableau de bord',
        'Aperçu · données fictives': 'Aperçu du tableau de bord',
        'Créer mon espace de démonstration': 'Créer mon espace OPERA AI' if signups_open else 'Accéder à mon espace',
        'Changer de formule test': 'Changer de formule',
        'Tester le paiement Stripe': 'Souscrire à cette formule',
        'Aucun abonnement payant n’est proposé à ce stade.': '',
        "Aucun abonnement payant n'est proposé à ce stade.": '',
        'Aucun paiement réel.': '',
        'Pendant le pilote,': '',
    }
    for source, target in replacements.items():
        page = page.replace(source, target)
    if mode == 'prelaunch':
        page = page.replace('<section id="landing" class="landing">',
                            '<section id="landing" class="landing"><p class="notice">Accès anticipé. Les souscriptions ne sont pas ouvertes sur cet espace.</p>', 1)
    return page
