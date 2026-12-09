# OPERA AI Ultimate — intégrer la mise à jour majeure

## Référence et application unique

Le patch incrémental `opera-ultimate-majeure.patch` cible le clone `~/Downloads/opera-ai-verification`, branche `final-commercial-release`, HEAD `7756e91849b1d3cc9b43505ef3d8be4b357553fc`, **avec la précédente livraison déjà appliquée**, y compris ses fichiers non suivis. Une archive de cet état (incluant le dossier Git) a été conservée dans le dossier de travail privé. Le ZIP de livraison contient les fichiers de cette intervention. Aucun ancien patch n’est à réappliquer.

```sh
cd ~/Downloads/opera-ai-verification
git branch --show-current
git rev-parse HEAD
git status --short
git apply --check /chemin/absolu/opera-ultimate-majeure.patch
git apply /chemin/absolu/opera-ultimate-majeure.patch
git diff --check
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
```

Si le contrôle échoue, vérifier le diff en cours et la branche. Le patch a été vérifié sur l’état sauvegardé, sans publication. Après examen, sélectionner les fichiers concernés et créer un seul commit sur `final-commercial-release`. Le guide précédent décrit le contexte historique. Ce guide définit la procédure actuelle.

## Recette locale et environnement isolé

La suite crée une base SQLite temporaire et n’utilise aucun compte réel. La vérification et la récupération simulent le transport Brevo. Les tests Stripe simulent l’API et les événements. Le Dockerfile existant installe Poppler, Tesseract et les langues utilisées. Exécuter également les tests sur une image Linux, une base PostgreSQL de recette et les navigateurs cibles. Ne communiquer ni clé, ni URL secrète de base, ni jeton dans un rapport ou dans Git.

1. Restaurer le snapshot Neon existant sur une cible de recette isolée. Contrôler connexion, nombre d’organisations et de documents, plusieurs téléchargements et comparaison des octets. Vérifier la concurrence PostgreSQL.
2. Sur une **autre base vide**, initialiser `OPERA_MODE=prelaunch`, `OPERA_SIGNUPS_OPEN=1` et conserver les options d’envoi et de paiement à `0`. Créer uniquement des comptes fictifs. Redémarrer avec `OPERA_MODE=commercial`, sans activer Stripe Live. Vérifier la conservation des comptes et l’absence de création d’exemples depuis l’API. Ne réutiliser cette base peuplée de données fictives ni pour les clients ni pour les métriques de production.
3. Vérifier sur ordinateur et mobile l’inscription, l’état d’adresse vérifiée, la récupération après déconnexion, la limite de renvoi, un PDF texte, un scan OCR, un formulaire passif, l’enregistrement, le renouvellement et le téléchargement. Recetter séparément la réception Brevo sur une boîte autorisée. Un PDF embarquant des pièces jointes reste refusé. Préserver l’original et déposer une copie PDF créée avec la fonction Imprimer si le document le permet.
4. Recetter Stripe Sandbox sur une base de démonstration isolée. Vérifier le retour Checkout, la facturation mensuelle et annuelle, la résiliation, la reprise, les droits et les webhooks dupliqués. Vérifier le Customer Portal. Pour le passage en live, contrôler de nouveau les six prix et le compte Stripe avant toute activation. Les changements de périodicité Live passent par le portail et nécessitent sa configuration.

## Réglages d’activation

| Réglage | Utilisation |
|---|---|
| `OPERA_MODE` | `demo` par défaut, `prelaunch` pour accès anticipé sans Stripe, `commercial` pour l’espace client. La base est marquée `demo` ou `customer` au premier démarrage. Toute incompatibilité interdit le démarrage. Les modes pré-lancement et commercial peuvent partager la même base client. |
| `DATABASE_URL` | PostgreSQL/Neon avec TLS et base **dédiée initialement vide** pour l’espace client. Une base de pilote existante reste en mode `demo`. Aucun passage automatique des données pilotes en commercial. |
| `SECRET_KEY`, `COOKIE_SECURE`, `PUBLIC_URL` | Conserver un secret stable propre à chaque environnement, des cookies HTTPS et une URL publique HTTPS sans chemin. |
| `OPERA_SIGNUPS_OPEN` | `0` ferme l’inscription. Hors démo, l’ouverture est explicite avec `1`. |
| `OPERA_AUTH_EMAIL_ENABLED` | `0` par défaut. Avec `1` hors démo, le transport Brevo nécessite un expéditeur validé, `BREVO_SENDER_EMAIL` et `BREVO_API_KEY`. Les liens expirent en 30 minutes. L’app ne marque pas les adresses historiques comme vérifiées. |
| `STRIPE_ENVIRONMENT`, `STRIPE_LIVE_ENABLED` | Sandbox en mode `demo`. En commercial, `live` et `1` sont tous deux requis, après autorisation. La facturation est fermée tant qu’un prérequis manque. |
| `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` | Identifiants propres à l’environnement Stripe. Le webhook est `/webhooks/stripe` et attend les événements `customer.subscription.created`, `updated` et `deleted` avec leurs noms complets. |
| `STRIPE_PRICE_ESSENTIAL_MONTHLY`, `STRIPE_PRICE_ESSENTIAL_ANNUAL`, `STRIPE_PRICE_PROFESSIONAL_MONTHLY`, `STRIPE_PRICE_PROFESSIONAL_ANNUAL`, `STRIPE_PRICE_BUSINESS_MONTHLY`, `STRIPE_PRICE_BUSINESS_ANNUAL` | Six identifiants Price live distincts. Vérifier la devise EUR, le montant et la périodicité contre le catalogue existant. |
| `OPERA_SUPPORT_EMAIL` | Adresse publique de support validée. |
| Autres réglages | Voir `.env.example` et le guide historique pour administration, audience, assistant et ordonnanceur. Les relances automatiques restent désactivées hors démo dans cette livraison. |

Les trois nouvelles tables `deployment_partition`, `account_links` et `verified_addresses` sont additives. Le démarrage crée les tables manquantes. Ne pas supprimer la table de partition pour contourner le contrôle.

Après autorisation, noter le commit de déploiement et conserver les variables associées. Déployer manuellement. Pour un incident Stripe ou e-mail, couper `STRIPE_LIVE_ENABLED` et/ou `OPERA_AUTH_EMAIL_ENABLED` et relancer ce candidat. Pour suspendre l’ouverture, repasser à `prelaunch` avec inscriptions fermées sur **la même base client**. Un ancien binaire ne connaît pas la séparation des modes. Le retour à `7756e91` concerne le pilote sur sa base d’origine. Conserver les écritures client et ne pas restaurer le snapshot sur la base active sans plan de rapprochement.

[Brevo — e-mails transactionnels](https://developers.brevo.com/reference/send-transac-email) · [Stripe — changement d’abonnement](https://docs.stripe.com/api/subscriptions/update)
