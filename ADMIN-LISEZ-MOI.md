# OPERA AI — Dashboard fondateur (démonstration)

Base : OPERA-AI-2.0-Lancement-Demo.zip. Aucun changement de mode Stripe, de tarifs, de clés existantes ni de schéma des tables clients. Une nouvelle table `founder_audience_daily` est créée au démarrage.

## Déploiement
1. Sauvegarder la version GitHub actuelle (noter le commit Render qui fonctionne) et comparer les fichiers si des changements ont été faits depuis l'archive de lancement.
2. Dans GitHub, déposer les fichiers de l'archive en conservant les chemins. La mise à jour minimale est : `app/main.py`, `app/admin.py`, `app/static/admin.html`, `app/static/index.html`, `app/static/logo.png`, `app/static/icon.png`, `tests/test_admin.py`, et ce guide. Ne supprimer aucun autre fichier ni secret. Les fichiers de la version complète sont fournis pour faciliter la restauration.
3. Render > opera-ai > Environment > Add Environment Variable : `FOUNDER_ADMIN_PASSWORD` avec un mot de passe **aléatoire d'au moins 32 caractères**, créé dans votre gestionnaire de mots de passe et conservé uniquement dans celui-ci et Render. Ne jamais le mettre dans GitHub ou une capture. `AUDIENCE_ENABLED=0` permet de désactiver la collecte ; par défaut elle est activée.
4. Save Changes, puis déployer le dernier commit si nécessaire. Vérifier Deploy succeeded et /health.
5. Ouvrir https://opera-ai-0i54.onrender.com/admin dans une fenêtre privée, identifiant `admin`, mot de passe de Render. L'accès utilise HTTP Basic sur HTTPS, indépendant des comptes clients ; aucune inscription client ne donne ce privilège. Il n'y a pas de second facteur dans cette version. Fermer toutes les fenêtres privées après consultation ; le navigateur peut conserver les identifiants durant la session. Retirer la variable ou la changer pour révoquer l'accès.
6. Vérifier l'accès depuis une fenêtre sans identifiants : réponse 401 ; les API admin sont également protégées. Ouvrir le site public hors connexion client, actualiser le dashboard : une vue doit apparaître. Vérifier les comptes et les abonnements de test. Vérifier ensuite les fonctionnalités client habituelles. Ne pas saisir de documents réels pendant le pilote.

## Mesures et limites
- Pages vues publiques anonymes (requêtes GET de la racine sans cookie de session, sans identifiant de visiteur, avec exclusion simple de robots et respect DNT/GPC). Ne mesure pas les visiteurs uniques, les clics internes ou les conversions individuelles. Certaines vues peuvent être manquées ou dupliquées. Les agrégats sont conservés jusqu'à 366 jours lors du nettoyage à la prochaine visite mesurée. Les journaux du serveur sont distincts.
- Pour la provenance, utiliser les liens `/?utm_source=linkedin`, `/?utm_source=instagram`, `/?utm_source=unikt`, etc. Les sources sont classées dans des catégories fixes ; un référent absent donne Direct / inconnu. Pas de garantie d'attribution précise.
- Comptes et inscriptions issus de Neon et de l'audit existant ; les états des abonnements sont les derniers états locaux synchronisés par les webhooks existants, pas une réconciliation temps réel complète. Les dates sélectionnées filtrent les vues, inscriptions et factures test ; les statuts et l'utilisation sont des instantanés actuels.
- MRR test théorique sur abonnements actifs reconnus, hors essais ; annuel divisé par 12. Factures test lues sur demande (maximum 500 factures Stripe, signalement si résultat partiel), limitées aux identifiants clients OPERA. Ce n'est pas un relevé bancaire net des remboursements ou frais. Les vrais paiements restent désactivés.
- Le dashboard est en lecture seule. Pas de suppression de compte, de gestion des documents clients, de modification d'abonnement ni de remboursement depuis cet écran. La configuration des services n'est pas une mesure de disponibilité ou de quotas.
- Le référencement de base est amélioré (titre, meta description, métadonnées sociales, favicon, robots.txt). Cela ne garantit pas une indexation ni un classement. Search Console et le domaine propre restent à traiter séparément.
- Avant production : sécurisation renforcée de l'administration (MFA), validation des paiements réels, politique de confidentialité et revue de la sécurité et des données, formalités commerciales. Aucune activation automatique de ces fonctions.

## Validation locale
`python -m pytest -q` : 40 tests passés (SQLite temporaire, intégrations Stripe simulées). Deux avertissements de dépréciation Starlette préexistants. Pas de test sur votre base Neon ni sur votre compte Stripe réel. Vérification du déploiement nécessaire.
