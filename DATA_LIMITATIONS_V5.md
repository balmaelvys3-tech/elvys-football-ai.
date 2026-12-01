# ELVYS V5 — périmètre des données et marchés

## Ce que le moteur utilise actuellement

- Résultats historiques Open Matchday (CSV public) pour la forme récente.
- Séparation domicile/extérieur à partir des résultats disponibles.
- Moyennes de buts de la compétition, avec régression vers une moyenne de référence si l'échantillon est faible.
- Ratings Elo calculés uniquement avec les résultats antérieurs à la date du match.
- Pondération temporelle des résultats (demi-vie de 75 jours).
- Distribution des scores finaux Poisson avec correction Dixon-Coles.
- Un seul score exact principal : le score ayant la probabilité la plus élevée dans cette distribution.

## Marchés calculables à partir des scores finaux

- 1X2 et double chance.
- BTTS.
- Over/Under 0.5, 1.5, 2.5, 3.5 et 4.5.
- Handicaps européens -2, -1, +1 et +2.

Ces marchés sont des probabilités dérivées du même modèle. Ils ne constituent pas des sources indépendantes, ni des cotes de bookmakers.

## Marchés non proposés actuellement

- HT/FT : pas de données de mi-temps fiables dans la source actuelle.
- Buteurs : pas de compositions, de titulaires ni de statistiques individuelles de joueurs.
- Cartons : pas de données d'arbitre, de fautes et de discipline.
- Corners : pas de statistiques de corners disponibles dans le jeu de données utilisé.

Ne pas produire de faux pourcentages pour ces marchés.

## Facteurs de contexte non vérifiés

La source actuelle ne permet pas de confirmer de façon fiable, pour chaque rencontre :
- blessures et joueurs incertains ;
- suspensions ;
- compositions probables et officielles ;
- état, dimensions et type de pelouse ;
- météo au stade ;
- enjeu réel, motivation et situation du vestiaire ;
- fatigue, déplacements et rotation ;
- identité et tendances statistiques de l'arbitre.

L'API expose ces éléments comme indisponibles. Le moteur ne doit pas les traiter comme neutres confirmés et ne doit jamais inventer leur contenu.

## Sources externes

Open Matchday est la source de résultats/calendrier connectée. Forebet, FootballPredictions.net et BettingClosed ne sont pas connectés et ne doivent pas être présentés comme intégrés.

## Règles de validation et de sécurité

- Une prédiction de match doit être enregistrée avant le coup d'envoi.
- Une prédiction enregistrée ne doit pas être réécrite après coup d'envoi.
- Les résultats historiques ne doivent jamais créer une nouvelle prédiction.
- Les probabilités des marchés dérivés doivent rester cohérentes.
- La branche de travail V5 ne doit pas modifier `main`, `sauvegarde-v4` ni les paramètres de déploiement Render.
