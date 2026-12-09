# Recette finale commerciale — 9 décembre 2026

Patch incrémental destiné au clone déjà modifié, correspondant à l'archive OPERA-AI-FINAL.tar.gz. Ne pas appliquer directement sur main ni sur le commit d'origine sans les deux patchs précédents.

## Validation locale

1. Conserver la sauvegarde et vérifier `git apply --check` avant application.
2. Construire une nouvelle image Docker et tester en SQLite isolé, sans réseau ni secrets réels :

```sh
docker build -t opera-ai-commercial-final .
docker run --rm --network none -v "$PWD/tests:/app/tests:ro" -e DATABASE_URL=sqlite:////tmp/opera-test.db -e OPERA_SIGNUPS_OPEN=1 --entrypoint python opera-ai-commercial-final -m pytest -q -p no:cacheprovider
```

3. Vérifier dans Safari, sur une instance commerciale locale avec base distincte et paiements désactivés : import PDF et rafraîchissement sans rechargement, dépôt et validation, paramètres, export ZIP, changement d'adresse et fermeture d'un compte fictif. Le test Chromium automatisé dans l'environnement de préparation a été bloqué par sa politique de navigation locale ; il ne constitue pas une validation navigateur.

## Avant toute ouverture réelle

- Tester PostgreSQL dans une base isolée et la restauration Neon sur une cible distincte ; préserver la base de production, les données et le suivi historique. Les bases de démonstration et client restent séparées : ne pas convertir une base de démonstration en base client sans procédure de migration vérifiée.
- Configurer PUBLIC_URL en HTTPS, COOKIE_SECURE=1, SECRET_KEY, OPERA_SUPPORT_EMAIL et la politique de confidentialité/CGV avec les informations légales réelles. Ne jamais committer de secrets. Fermer les inscriptions pendant la recette de production.
- Vérifier l'adresse expéditrice Brevo, activer OPERA_AUTH_EMAIL_ENABLED et tester sur des boîtes contrôlées : vérification, récupération, changement d'adresse, révocation des sessions.
- Tester les paiements Stripe en sandbox et les webhooks signés. Vérifier les six prix, l'essai applicatif, les paiements refusés, les annulations, réactivations, changements de formule, renouvellements, remboursements et isolation des comptes. Configurer le portail Stripe pour les six prix et les changements avec confirmation hébergée. Ne pas activer Live avant validation du compte marchand et autorisation explicite. Voir .env.example pour les variables ; STRIPE_LIVE_ENABLED reste désactivé par défaut. Les événements charge.succeeded, charge.captured, charge.refunded et charge.updated doivent être livrés au webhook /webhooks/stripe en plus des événements d'abonnement déjà nécessaires (voir code). Le tableau de bord comptabilise uniquement les charges Live reçues et associées, nettes des remboursements, avant frais, hors litiges et sans reprise automatique de l'historique ; ce n'est pas le solde bancaire.
- Relances : configurer le déclencheur authentifié du job /jobs/reminders, tester en conditions isolées avec Brevo ; OPERA_COMMERCIAL_REMINDERS_ENABLED reste désactivé par défaut. Autoriser les comptes vérifiés explicitement et chaque document. Une réponse incertaine du fournisseur demande un contrôle manuel, pas un renvoi automatique.
- Fermeture : les comptes sans historique de facturation et mono-utilisateur peuvent fermer eux-mêmes leur espace après confirmation ; les autres passent par le support afin de préserver les obligations comptables et éviter une suppression d'espace partagé.
- Render gratuit : le délai de réveil à froid reste une contrainte d'hébergement. Ne pas promettre de service toujours actif ni de relances garanties avant recette du déclencheur.

Ne fusionner ni déployer avant validation de ces points. Aucun paiement, envoi réel ou changement de production n'est effectué par ce patch seul.
