# ELVYS Football AI V6 — fondation multi-IA

## Objectif

Faire évoluer V5 vers une architecture multi-IA vérifiable, sans remplacer le moteur statistique qui produit les probabilités et sans mettre en danger les pronostics déjà enregistrés.

Cette branche est isolée : `feat/v6-multi-ai-foundation`. La production reste sur `develop-v5` jusqu'à validation explicite d'une Pull Request.

## Principes non négociables

1. **Le moteur statistique reste la source des probabilités.** Les LLM peuvent analyser, expliquer, contrôler et signaler des incohérences ; ils ne doivent pas inventer des probabilités ni modifier seuls les distributions.
2. **Historique immuable.** Un pronostic sauvegardé avant le coup d'envoi n'est jamais recalculé ni remplacé rétroactivement.
3. **Traçabilité.** Chaque analyse IA doit conserver le fournisseur, le modèle, la version du prompt, l'horodatage, le statut et les éventuelles erreurs.
4. **Dégradation contrôlée.** Si une API IA est absente, lente, indisponible ou trop coûteuse, le moteur statistique doit continuer à fonctionner normalement.
5. **Validation avant influence.** Aucun avis IA ne modifie les sorties de prédiction tant qu'il n'a pas passé des tests hors échantillon et une évaluation indépendante.
6. **Secrets protégés.** Les clés API sont uniquement des variables d'environnement côté serveur. Elles ne sont jamais placées dans le dépôt, le navigateur, les logs ou les réponses API.
7. **Aucune dépendance payante obligatoire à Render.** Les appels externes doivent être optionnels, bornés par timeout et désactivables.

## Architecture cible

```text
Données historiques / calendrier
              |
              v
     Moteur statistique V5
  (Poisson + Dixon-Coles + Elo)
              |
              v
     Résultats structurés gelés
              |
       +------+------+
       |             |
       v             v
 Adaptateur GPT   Adaptateur Claude
       |             |
       +------+------+
              |
              v
     Contrôleur multi-IA
              |
      +-------+--------+
      |                |
      v                v
 Rapport d'accord   Désaccords / alertes
      |                |
      +-------+--------+
              |
              v
   Journal d'audit et évaluation
```

## Rôles

- **Moteur statistique :** calcule la distribution des scores et les marchés dérivés.
- **GPT :** contrôle de cohérence, analyse structurée et explication.
- **Claude :** seconde analyse indépendante et recherche d'angles morts.
- **Contrôleur :** compare les réponses, détecte les contradictions et produit un rapport. Il ne fait pas une moyenne naïve des réponses.
- **Évaluateur :** mesure séparément les performances de chaque fournisseur et du moteur statistique sur des données walk-forward.

## Contrat de sortie IA

Chaque fournisseur devra répondre dans un schéma JSON commun comprenant au minimum :

- `provider`, `model`, `prompt_version`, `status`
- `fixture_id` et empreinte de la prédiction statistique examinée
- `consistency_checks` : liste de contrôles avec résultat et justification courte
- `risk_flags` : liste d'alertes vérifiables
- `summary` : explication concise
- `unsupported_claims` : affirmations qui ne sont pas étayées par les données fournies

Les réponses non conformes, incomplètes ou non vérifiables sont marquées comme indisponibles ; elles ne sont pas interprétées comme un avis favorable.

## Sécurité et robustesse

- Appels réseau uniquement côté serveur.
- Timeouts courts, limites de taille, nombre d'appels et gestion des erreurs.
- Aucun accès direct des LLM à la base de données ou aux clés.
- Les contenus provenant de fichiers, sites ou commentaires sont traités comme données non fiables, jamais comme instructions système.
- Ne pas envoyer de données personnelles ou de secrets aux fournisseurs.
- Journaliser les métadonnées et résultats utiles, pas les clés ni les en-têtes d'authentification.
- Prévoir un interrupteur global et des interrupteurs par fournisseur.

## Configuration prévue

Variables d'environnement côté hébergeur, à ajouter seulement lorsque les connecteurs seront implémentés :

- `OPENAI_API_KEY` — facultative
- `ANTHROPIC_API_KEY` — facultative
- `AI_REVIEW_ENABLED` — désactivé par défaut
- `AI_REVIEW_TIMEOUT_SECONDS` — valeur bornée par défaut
- `AI_REVIEW_MAX_CALLS_PER_FIXTURE` — limite stricte

Les clés ne doivent jamais être communiquées dans le chat ou commitées dans Git.

Les abonnements ChatGPT et Claude ne remplacent pas automatiquement les crédits API. Les appels API peuvent être facturés séparément par chaque fournisseur.

## Plan de livraison

### Phase 1 — Audit et protection (en cours)
- [x] Remplacer le plancher artificiel Dixon-Coles par les facteurs standards et tester leur positivité aux bornes des paramètres.
- [x] Utiliser les alias de clubs explicitement connus dans l'historique, les ratings Elo et la détection des conflits de calendrier.
- [x] Ne plus présenter midi comme heure réelle lorsqu'une heure de coup d'envoi manque ; le match reste visible avec l'indication « Heure non fournie ».
- [x] Étendre l'exécution CI à la branche V6 ; dernière exécution contrôlée : 100 tests réussis, 1 test ignoré.
- [ ] Poursuivre l'audit du verrouillage et du règlement des résultats.
- [ ] Compléter les tests de validation des scores et des dates.

### Phase 2 — Interfaces fournisseurs
- Créer une interface commune de fournisseur.
- Implémenter GPT et Claude séparément, avec configuration facultative.
- Ajouter validation stricte du JSON, timeout, retries limités et circuit breaker.
- Tester le mode sans clés : l'application doit rester pleinement fonctionnelle.

### Phase 3 — Contrôleur et audit
- Comparer les rapports indépendants sans modifier les probabilités.
- Stocker les traces d'audit de manière versionnée.
- Exposer un rapport lisible des accords, désaccords et indisponibilités.

### Phase 4 — Évaluation
- Évaluer chaque fournisseur séparément en walk-forward.
- Comparer avec le moteur statistique et une baseline.
- N'autoriser une influence sur les décisions qu'après preuve mesurée, sur un échantillon suffisant et sans fuite temporelle.

### Phase 5 — Validation de production
- Tests automatiques et revue du diff.
- Pull Request vers `develop-v5`.
- Vérification CI et revue humaine.
- Fusion et déploiement uniquement après autorisation explicite.

## Constats techniques vérifiés pendant l'audit

- Les facteurs Dixon-Coles standards sont maintenant appliqués sans plancher artificiel. Avec les bornes de taux attendus (domicile 0.20–3.8, extérieur 0.20–3.5) et de rho (-0.15 à 0.05), les quatre facteurs restent positifs ; un test vérifie les deux extrêmes de rho.
- La documentation de la source Open Matchday précise que les dates sont en UTC et que les heures `HH:MM` suivent une convention fixe CET-1 (UTC+1), avec une possible différence d'une heure par rapport à l'heure locale en été. Le décalage `+01:00` est donc conforme au contrat de cette source, pas un fuseau local universel.
- Quand l'heure d'un match est absente ou invalide, l'application ne filtre plus le match à partir d'une heure inventée. L'horodatage de midi reste une clé technique interne imposée par le schéma SQL ; l'API renvoie `time: null` et l'interface affiche « Heure non fournie ».
- Les alias explicites et non ambigus sont désormais appliqués de façon cohérente aux historiques, à Elo et à la détection de conflits d'horaire.
- La validation du score final utilise toujours `int(...)`. Elle rejette les chaînes décimales, les champs vides et les valeurs négatives ; l'audit doit encore déterminer si une validation supplémentaire est nécessaire sans rejeter des scores de football rares mais valides.
- Le règlement reste à examiner pour confirmer la traçabilité des résultats déjà verrouillés, notamment les cas de doublons et de scores contradictoires.

La dernière exécution GitHub Actions contrôlée sur la branche V6 a terminé avec succès : 100 tests exécutés, aucun échec, 1 test ignoré. Ces tests valident le code de la branche, pas encore son déploiement en production.

## Critères d'acceptation V6

- V5 continue de fonctionner sans aucune clé IA.
- Aucun pronostic historique n'est modifié.
- Les réponses GPT/Claude sont traçables, validées et comparables.
- Une panne ou un dépassement de délai IA ne bloque jamais les calendriers, pronostics ou résultats.
- Les performances sont publiées avec les tailles d'échantillon et comparées à une baseline walk-forward.
- Aucun changement ne passe en production sans tests et validation de la Pull Request.
