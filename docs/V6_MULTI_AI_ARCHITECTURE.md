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
- Vérifier la correction Dixon-Coles et ses contraintes mathématiques.
- Renforcer la validation des scores et des dates.
- Examiner le verrouillage des pronostics et le règlement des résultats.
- Ajouter des tests de non-régression et de non-fuite temporelle.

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

## Risques techniques déjà identifiés pendant l'audit

- La fonction de distribution applique actuellement un plancher de `0.70` aux facteurs Dixon-Coles. Ce plancher peut déformer la correction statistique ; sa suppression ou son remplacement doit être accompagné de contraintes de positivité et de tests numériques.
- La conversion des heures de calendrier ajoute actuellement un décalage fixe `+01:00`. Il faut d'abord établir le fuseau réel des sources avant de modifier ce comportement.
- La validation du score final utilise `int(...)` et doit être testée contre les valeurs décimales, chaînes vides, nombres négatifs et valeurs aberrantes.
- Le règlement des résultats doit rester conservateur en cas de doublons ou de scores contradictoires.

Ces points sont des pistes d'audit, pas des corrections déjà appliquées.

## Critères d'acceptation V6

- V5 continue de fonctionner sans aucune clé IA.
- Aucun pronostic historique n'est modifié.
- Les réponses GPT/Claude sont traçables, validées et comparables.
- Une panne ou un dépassement de délai IA ne bloque jamais les calendriers, pronostics ou résultats.
- Les performances sont publiées avec les tailles d'échantillon et comparées à une baseline walk-forward.
- Aucun changement ne passe en production sans tests et validation de la Pull Request.
