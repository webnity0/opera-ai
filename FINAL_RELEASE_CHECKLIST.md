# OPERA AI Ultimate — matrice de validation finale

État au 8 décembre 2026. **Candidat local à intégrer sur `final-commercial-release`. Ouverture commerciale suspendue.**

Référence utilisée : export local `Downloads/opera-ai-final-commercial-release`. Comparaison récursive identique à l’export `opera-ai-main-2` hors métadonnées Finder. Le propriétaire a identifié `7756e91` sur GitHub et Render. Les exports sans dossier Git ne permettent pas de vérifier leur SHA par eux-mêmes et le terminal ne résout pas GitHub. Le patch est vérifié sur l’export local de référence. L’appliquer d’abord avec `git apply --check` sur la branche distante effectivement récupérée.

**Statuts** · T = implémentée et testée localement · I = implémentée, recette fonctionnelle non exécutée · V = déjà présente et vérifiée · B = bloquée par une dépendance externe ou l’environnement · N = non réalisée. Les lignes composées explicitent les résultats par sous-ensemble.

| § | Priorité | Exigences et état |
|---|---|---|
| 1 | P0 | **T** Corrections sur l’export existant, tests et patch. **B** Recette commerciale complète. |
| 2 | P0 | **V** FastAPI, SQLAlchemy, Docker, interfaces, intégrations présentes dans l’export. **B** SHA et branche GitHub vérifiables à distance. |
| 3 | P0 | **V** Préparation déclarée par le propriétaire reprise sans répéter les actions. **B** Restauration réelle du snapshot Neon. |
| 4 | P0 | **T** Aucun paiement réel, modification distante, migration destructive, changement de forfait ni dépense. Tarifs et identité conservés. |
| 5 | P0 | **T** Patch précédent contrôlé et réintégré sur l’export, conflits dans les deux fichiers résolus par blocs. **B** Validation de l’application sur le clone distant. |
| 6 | P0 | **T** Les deux accueils sont identiques octet pour octet. FastAPI et Docker utilisent `app/static/index.html`; l’autre copie a été synchronisée. |
| 7 | P0/P1 | **T** Démarrage SQL consolidé, restrictions d’import, webhook renforcé. **I** Libellés de fichiers et garde de soumission. **B** Recette OCR, fournisseurs. **N** Revue exhaustive des boutons et implémentation complète des fonctions manquantes ci-dessous. |
| 8 | P2 | **T** Collecte d’audience après la réponse et assets allégés. **B** Comparaison avant/après sur Render Free et mesure de navigation. |
| 9 | P1 | **T** Fermeture explicite des inscriptions par configuration. **V** Paiement live bloqué. **N** Séparation complète des trois modes et remplacement de tous les libellés de démonstration. |
| 10 | P2 | **I** Premiers pas et contrôle de fichiers en français, design et logo existants conservés, syntaxe vérifiée. **B** Recette mobile, tablette et clavier. |
| 11 | P1 | **I** Verrou visuel de l’authentification pendant la soumission. **N** Garantie de soumission unique et de feedback sur chaque formulaire métier. |
| 12 | P1 | **V** Connexion et révocation existantes testées. **N** Demande de réinitialisation, jetons de récupération et vérification d’adresse e-mail. |
| 13 | P1 | **T** Correction du lecteur, import, téléchargement, renouvellement, collecte. **T** Message dédié aux formulaires et signatures. **N** Acceptation et conservation des originaux interactifs ou signés. |
| 14 | P1 | **V** Docker déclare Tesseract, Poppler et les packs de langues. **B** Test OCR d’image ignoré faute de Tesseract local. |
| 15 | P0 | **V** Quotas et contenu stocké en base, lecture comparée sur SQLite. **B** Taille réelle, rétention, verrous et restauration avec PostgreSQL/Neon. |
| 16 | P1 | **V** Création, modification et isolation couvertes par la suite. **N** Harmonisation de tous les filtres et prévention exhaustive des doublons. |
| 17 | P1 | **V** Import groupé, aperçu Excel et cas rejetés déjà couverts. **N** Matrice complète des encodages, séparateurs et résultats partiels. |
| 18 | P1 | **T** Clés de types normalisées, alias URSSAF et Kbis. **V** Chantiers et pièces attendues testés. **N** Taxonomie exhaustivement maintenue. |
| 19 | P1 | **V** Brouillons, modèles et envoi simulé. **T** Code de diagnostic générique pour les échecs des relances. **B** Recette réelle de Brevo. **N** Envoi commercial à des tiers et garanties complètes contre les doublons. |
| 20 | P1 | **V** Assistant local et scénarios Groq simulés. **B** Recette fournisseur et mesure de latence ou de coûts. |
| 21 | P0 | **T** Vérification des événements et de l’identité abonnement/client en simulation. **V** Six tarifs et routes de gestion testées en simulation. **B** Sandbox réel, verrous PostgreSQL. **N** Idempotence complète des opérations et activation live. |
| 22 | P0 | **V** Quotas et restrictions existants vérifiés pour les scénarios couverts. **B** Vérification concurrente exhaustive sur PostgreSQL. |
| 23 | P0/P2 | **V** Accès administrateur et classification prospects de la branche conservés et testés. **N** Couverture complète des métriques et authentification renforcée de type MFA. |
| 24 | P2 | **V** Vitrine publique, tarifs et FAQ présents. **I** Contact configurable. **N** Vitrine statique indépendante et parcours commercial entièrement activable. |
| 25 | P2 | **V** Sitemap, favicon et métadonnées déjà présents. **N** Audit SEO complet et indexation après déploiement. |
| 26 | P2 | **I** Contrôles de sélection et décompte en français. **N** Recette linguistique exhaustive du navigateur. |
| 27 | P1 | **V** Exports existants CSV, JSON, PDF et ICS couverts par la suite. **N** Export groupé de l’ensemble des pièces PDF. |
| 28 | P0 | **T** Contrôles anti-dépassement, charges Stripe live refusées, journal sans valeurs de requête. **V** Isolation PDF, routes privées et admin couverte par les tests existants. **B** Audit des dépendances et tests PostgreSQL de concurrence. |
| 29 | P1 | **I** Coordonnée de support fournie par configuration. **B** Informations légales, CGV, confidentialité et rétention à valider avec les données réelles. |
| 30 | P0 | **T** Suite locale avant/après et tests supplémentaires. **B** Docker, PostgreSQL, OCR et fournisseurs. **N** Tests des fonctionnalités non implémentées. |
| 31 | P2 | **T** Syntaxe des scripts et cohérence des copies vérifiées. **B** Parcours navigateur sur une instance isolée et affichages multi-écrans. |
| 32 | P2 | **V** Aucun coût engagé. **B** Estimation des coûts par client sans données d’usage ni mesures fournisseurs. |
| 33 | P0 | **V** Évaluation fondée sur résultats et limites. **B** Objectif 9/10 non démontré. |
| 34 | P0 | **T** Patch Git et ZIP des fichiers modifiés, application locale vérifiée. **B** Push et vérification directe de la branche distante. |
| 35 | P0 | **T** Procédure de validation, déploiement et retour arrière fournie. **B** Restauration effective et recette Render. |
| 36 | P0 | **T** Rapport intégré, résultats, écarts, coûts, fichiers et actions restantes. |
| 37 | P0 | **T** Une seule livraison, sur l’export exact disponible, aucune mutation distante. **B** Qualification finale commerciale. |
| 38 | P0/P1 | **T** Checklist, paramètres d’inscription, support validé en API et diagnostic sans valeurs de requête. **I** Onboarding, aide et support en navigateur. **N** Instrumentation détaillée fournisseur par fournisseur et activation commerciale complète par configuration. |

## Mesures et tests

- Référence locale : **34 réussis, 5 échecs PDF, 1 ignoré**. Le lecteur PDF s’arrêtait sous macOS en relevant un plafond système.
- Candidat : **53 réussis, 0 échec, 1 ignoré**. Trois avertissements TestClient liés aux dépendances de test. Test sur SQLite temporaire, exécution locale des traitements PDF, intégrations simulées. Les nouveaux tests couvrent les corps invalides, les événements Stripe malformés signés, la fermeture des inscriptions, la configuration du support, la normalisation et la confidentialité des journaux.
- PostgreSQL local : les essais de connexion TCP et socket à un serveur de test n’ont pas permis d’exécuter la recette. Aucun accès à la base de production. Les déclarations des modèles et colonnes sont inchangées. Le changement de démarrage regroupe les appels existants à `create_all`; il ne contient ni `DROP`, ni `ALTER`, ni migration de données.
- Assets PNG : **318 707 → 45 491 octets**, soit **−85,7 %** sur les deux fichiers. Le calcul du trafic est envoyé après la réponse. Le temps de premier chargement Render doit être mesuré séparément.
- Évaluation : les protections API, parcours documentaires et tests de non-régression offrent des preuves locales. Le design mobile, l’expérience navigateur, le SEO réel, la restauration, les relances réelles, l’IA fournisseur et la facturation live restent insuffisamment mesurés pour une note de lancement par domaine ou globale.

## Mise à jour majeure — état de livraison

Référence exacte vérifiée dans le clone local : `final-commercial-release` sur `7756e91849b1d3cc9b43505ef3d8be4b357553fc`, avec corrections locales et fichiers non suivis déjà présents. Le bloc ci-dessous remplace les états historiques correspondants du tableau précédent.

| Périmètre du cahier des charges actualisé | Statut et preuve |
|---|---|
| 1–6, source et sauvegarde | **T** Clone et SHA vérifiés, sauvegarde intégrale avant édition, travail sur copie du clone. Aucun push, aucune dépense. |
| 7, trois modes | **T** Garde de démarrage et frontière de données démo/client. Tests de redémarrage sur SQLite, accès démo interdit dans les modes client. **I** Présentation commerciale et métadonnées adaptées. **N** Revue visuelle exhaustive de tous les textes et espaces d’administration. |
| 8–11, PDF, OCR, documents | **T** Formulaire AcroForm passif ReportLab et conservation octet pour octet, rejet des pièces jointes et d’un formulaire dynamique synthétique. Les deux fichiers signalés contiennent `/AF` et `/EmbeddedFiles`. **B** OCR local, signature cryptographique réelle et recette Safari. **N** Refonte exhaustive de la page Documents. |
| 12, compte | **T** Réinitialisation, vérification, renvoi avec temporisation, révocation, expiration et usage unique. Transport simulé. **I** Formulaires, affichage du mot de passe et messages intégrés à l’interface. **B** Réception Brevo réelle. **N** Changement d’adresse e-mail en libre-service. |
| 13–17, expérience et métier | **V** Parcours d’entreprise et de chantier existants couverts par la suite. **N** Refonte générale et correction universelle des doubles clics. |
| 18–22, relances et modules existants | **V** Relances manuelles et comportement existant du pilote. **T** Désactivation serveur des envois programmés hors démo. **N** Ordonnanceur commercial et amélioration générale des modules existants. |
| 23–26, Stripe et droits | **T** Activation Live à plusieurs conditions, prix distincts, webhooks simulés, rejet d’un autre environnement et droits associés au bon client et au bon prix. Aucun tarif modifié. **B** Recette Stripe et concurrence PostgreSQL. **I** Gestion Live préparée dans l’application et le portail. Une réconciliation exhaustive des paiements reste à qualifier. |
| 27–33, stockage, admin et vitrine | **V** Exports et contrôle d’accès existants. **I** Rendu public par mode, séparation des bases. **N** Export complet des PDF, nouvelles métriques administratives, revue finale des textes légaux et SEO. |
| 34–38, performances et sécurité | **T** Changements de schéma additifs, compilation PostgreSQL, protections de parsage existantes maintenues et contrôles supplémentaires de structure. **B** Mesures Render et recette de restauration réelle. |
| 39–46, validation et livraison | **T** Suite locale et vérification d’application du patch incrémental. **B** Docker, PostgreSQL/Neon, Brevo, Stripe fournisseur, Safari/mobile, test OCR et qualification commerciale. |

Résultat avant cette intervention : 53 réussis, 1 ignoré. Résultat après : 63 réussis, 0 échec, 1 ignoré (Tesseract), trois avertissements de dépendances de test. Aucun paiement, e-mail réel ou déploiement n’a été effectué. L’objectif 9/10 demeure non démontré. Les conditions de sortie sont dans le [guide](GUIDE-VALIDATION-MAJEURE.md).
