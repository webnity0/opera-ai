# Intégrer le candidat final-commercial-release

La procédure s’appuie sur la branche et le snapshot déjà créés, ainsi que sur Auto-Deploy déjà désactivé. Le SHA de retour arrière communiqué pour Render est `7756e91`. Consulter [la matrice de validation](FINAL_RELEASE_CHECKLIST.md) avant l’ouverture commerciale.

## 1. Intégrer le patch sur la branche existante

Depuis le clone GitHub, avec un arbre de travail propre et après avoir téléchargé le patch :

```sh
git fetch origin
git switch final-commercial-release
git merge --ff-only origin/final-commercial-release
git status --short
git log -1 --oneline
git apply --check /chemin/absolu/opera-final-release.patch
git apply /chemin/absolu/opera-final-release.patch
git diff --check
git status --short
python -m pip install -r requirements.txt
python -m pytest -q
```

Si le test d’application échoue, interrompre l’intégration avant d’écraser un fichier et comparer les modifications de la branche. Le ZIP contient uniquement les chemins modifiés ou ajoutés pour inspection. Sur une branche propre où l’application et les tests passent, sélectionner les fichiers contrôlés, faire un commit unique et pousser exclusivement sur `final-commercial-release`. La recette locale ne nécessite aucun secret.

### Fichiers et reprise du patch précédent

- `app/main.py`, `app/admin.py`, `app/rc10.py`, `app/release.py` : relecture et intégration manuelle des blocs de démarrage, d’audience, de transfert et de paiement. La classification prospects, le sitemap et le tableau de bord de l’export sont conservés.
- `app/static/index.html`, `static/index.html`, `app/static/deposit.html`, `app/static/logo.png`, `app/static/icon.png` : reprise des libellés, du verrou d’authentification et des images allégées. Les deux accueils ont été synchronisés après ajout des premiers pas et du lien de support.
- `app/pdf_worker.py`, `app/pdf_tools.py` : correction des plafonds et message spécifique pour formulaire/signature.
- `app/launch_config.py`, `.env.example` : nouveaux paramètres de préparation. `FINAL_RELEASE_CHECKLIST.md` et ce guide remplacent les instructions de la livraison fondée sur les anciennes archives.
- `tests/test_rc2.py`, `tests/test_rc3.py`, `tests/test_rc7.py`, `tests/test_release_guards.py` : identifiant de version, simulations Stripe conformes aux formats vérifiés et protections supplémentaires. Aucun fichier supprimé.

## 2. Recette isolée avant déploiement

Restaurer le snapshot Neon du 8 décembre dans une base de recette isolée et autorisée. Vérifier les comptes et les volumes, télécharger plusieurs PDF restaurés et comparer leurs octets lorsque des fichiers de référence sont disponibles. Ne jamais utiliser cette URL de production pour la suite de tests. Tester l’image Docker avec la copie de recette, vérifier `/health`, un PDF texte et scanné, le cycle documentaire, l’isolation des organisations, les requêtes concurrentes et l’administration. Faire les tests navigateur desktop/mobile et la recette Stripe **Sandbox** uniquement.

Dans les variables de l’environnement de validation :

| Variable | Rôle |
|---|---|
| `DATABASE_URL` | URL PostgreSQL isolée, avec TLS selon la configuration Neon. |
| `SECRET_KEY`, `COOKIE_SECURE` | Secret stable propre à l’environnement, au moins 48 caractères sur Render, et cookies HTTPS avec `1`. |
| `PUBLIC_URL` | URL publique HTTPS de l’instance pour intégrations et redirections. |
| `OPERA_SIGNUPS_OPEN` | `0` ferme l’inscription et conserve l’accès des comptes existants. `1` rétablit le comportement du pilote. |
| `OPERA_SUPPORT_EMAIL` | Adresse publique de support validée par le propriétaire. Un champ vide masque le lien. |
| `AUDIENCE_ENABLED`, `FOUNDER_ADMIN_PASSWORD` | Statistiques agrégées avec `1`. Secret administrateur indépendant d’au moins 32 caractères si la fonction est activée. |
| `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` | Clé secrète et secret de signature propres à Sandbox. Le mode live est bloqué dans ce candidat. |
| `BREVO_API_KEY`, `BREVO_SENDER_EMAIL` | Clé et expéditeur Brevo facultatifs. L’intégration pilote limite le destinataire. |
| `REMINDER_ALLOWED_ACCOUNTS`, `REMINDER_JOB_SECRET` | Liste de comptes autorisés séparés par des virgules et secret d’ordonnancement indépendant. Laisser vides lors des tests sans envoi. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Alternative SMTP existante lorsque Brevo n’est pas défini. Laisser vides lors des tests sans envoi. |
| `GROQ_API_KEY`, `GROQ_MODEL`, `OPENAI_API_KEY`, `OPERA_AI_MODEL` | Assistant externe facultatif. Laisser les clés vides pour conserver l’assistant local uniquement. |

Render définit `RENDER` et injecte le port `PORT`. Utiliser l’exemple `.env.example` pour identifier les variables. Les secrets restent dans l’interface du fournisseur. Aucune valeur live prête à copier n’est incluse.

## 3. Déploiement approuvé et retour arrière

Après recette et autorisation, fusionner la PR depuis la branche de validation vers `main`, noter le SHA, contrôler les variables et déclencher le déploiement de ce commit dans Render. Vérifier état Live, `/health`, connexion à un compte existant, PDF existant, refus inter-organisation et absence de paiement live. Le changement de code ne requiert aucune migration de données. Le démarrage crée seulement les tables qui manquent selon les modèles existants.

En cas d’incident, revenir au déploiement `7756e91` dans Render en vérifiant que les variables réutilisées pointent vers la bonne base. Sauvegarder l’état courant avant toute opération sur la base. Une restauration du snapshot vers la base active pourrait écraser des écritures plus récentes. Effectuer la restauration sur une cible séparée et décider du rapprochement des écritures avant une éventuelle bascule.

L’ouverture commerciale exige encore la récupération et la vérification des comptes, la recette PostgreSQL et Stripe, la séparation des modes, l’implémentation live, la vérification du compte marchand et les textes légaux. Ne pas remplacer les clés Sandbox par des clés live dans cette version.

[Déploiements Render](https://render.com/docs/deploys) · [Retours arrière Render](https://render.com/docs/rollbacks)
