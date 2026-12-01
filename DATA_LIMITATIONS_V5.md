# ELVYS V5 — périmètre des données et marchés

## Ce que le moteur utilise actuellement

- Résultats historiques Open Matchday (CSV public) pour la forme récente et les statistiques de match disponibles.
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

## Marchés avancés estimés avec les statistiques historiques

Open Matchday fournit aussi des scores de mi-temps, tirs, fautes, cartons et corners, mais seulement sur une partie des rencontres. ELVYS exploite ces champs lorsqu'un échantillon suffisant existe :
- HT/FT : fréquences historiques combinant les derniers matchs à domicile de l'équipe recevante et à l'extérieur de l'équipe visiteuse.
- Cartons : moyenne des cartons jaunes + rouges des matchs de référence (chaque carton compte comme une unité), puis estimation Over/Under par loi de Poisson.
- Corners : moyenne des corners totaux des matchs de référence, puis estimation Over/Under par loi de Poisson.
- Un marché reste indisponible si les deux équipes n'ont pas au moins deux observations valides par côté ; HT/FT demande au moins trois matchs valides pour chaque côté.
- Les nombres d'observations sont renvoyés dans l'API et affichés à côté des marchés.

Couverture publiée par Open Matchday : scores de mi-temps environ 20 % des résultats ; tirs/fautes/cartons et corners environ 19 % ; corners 1re/2e mi-temps sur les dix premières ligues. Les valeurs vides sont des données absentes, jamais des zéros.

## Marché buteur

Les noms des buteurs ne sont fournis que dans certains fichiers goals, et les titulaires/temps de jeu ne sont pas disponibles. ELVYS ne désigne donc pas un buteur comme pronostic fiable tant que la présence et le rôle du joueur ne peuvent pas être vérifiés.

Ne pas produire de faux pourcentages pour les marchés sans échantillon ou données adéquats.

## Contexte compétitif et fatigue — indicateurs partiels

ELVYS reconstitue, lorsque les résultats sont suffisants, un classement de la compétition avant le match, l'écart de points, les jours depuis le dernier match enregistré dans cette compétition, la charge de matchs sur 14 jours et les cinq dernières confrontations directes. Ces éléments sont affichés comme contexte et ne modifient pas encore les paramètres de buts attendus : leur effet doit être calibré sur un historique plus large avant d'être pondéré dans le modèle. Ils sont des indicateurs historiques, pas une preuve de motivation ou d'enjeu. Les matchs de coupe, amicaux ou autres compétitions peuvent manquer dans le calcul du repos.

## Facteurs de contexte non vérifiés

La source actuelle ne permet pas de confirmer de façon fiable, pour chaque rencontre :
- blessures et joueurs incertains ;
- suspensions ;
- compositions probables et officielles ;
- état, dimensions et type de pelouse ;
- météo au stade ;
- enjeu réel (titre, qualification, maintien), motivation et situation du vestiaire ;
- fatigue globale, déplacements, rotation et calendrier toutes compétitions confondues ;
- identité et tendances statistiques de l'arbitre.

L'API expose ces éléments comme indisponibles. Le moteur ne doit pas les traiter comme neutres confirmés et ne doit jamais inventer leur contenu.

## Sources externes

Open Matchday est la source de résultats/calendrier et de statistiques historiques connectée. Le projet source indique une actualisation quotidienne, une couverture variable par compétition et un usage informatif non commercial avec attribution. Forebet, FootballPredictions.net et BettingClosed ne sont pas connectés et ne doivent pas être présentés comme intégrés.

## Règles de validation et de sécurité

- Une prédiction de match doit être enregistrée avant le coup d'envoi.
- Une prédiction enregistrée ne doit pas être réécrite après coup d'envoi.
- Les résultats historiques ne doivent jamais créer une nouvelle prédiction.
- Les probabilités des marchés dérivés doivent rester cohérentes.
- La branche de travail V5 ne doit pas modifier `main`, `sauvegarde-v4` ni les paramètres de déploiement Render.


## Audit des fournisseurs gratuits — 1er décembre 2026

Objectif : trouver une source d'absences (blessures/suspensions) et de compositions qui soit gratuite, suffisamment large pour les compétitions déjà suivies par ELVYS, documentée et utilisable sans scraping interdit.

Résultat de l'audit des offres publiques consultées :

- **football-data.org** : offre gratuite permanente annoncée pour 12 compétitions, avec calendrier, scores et classements. Les données de composition et buteurs sont dans une offre payante « Free + Deep Data » affichée à 29 €/mois ; aucune couverture gratuite générale des blessures/suspensions n'a été confirmée. Ce fournisseur ne remplace donc pas Open Matchday pour la couverture mondiale et n'apporte pas gratuitement le flux d'absences recherché.
- **Sportmonks** : l'offre gratuite est limitée à la Danish Superliga et à la Scottish Premiership. Les fonctions blessures/suspensions et compositions sont annoncées dans la gamme de données, mais l'offre gratuite ne couvre que ces deux compétitions. Inadapté comme source globale pour ELVYS.
- **API-Football / API-Sports** : la documentation décrit bien des endpoints blessures/suspensions et compositions, mais le compte/API précédemment utilisé par le projet a été suspendu. Aucun nouvel accès gratuit fiable et opérationnel n'a été validé pour ce projet ; ne pas intégrer sans compte fonctionnel et conditions confirmées.
- **Forebet et BettingClosed** : leurs conditions/disclaimers restreignent la reproduction ou la réutilisation de leur contenu sans autorisation écrite. Pas de scraping ni de copie de leurs pronostics.
- **FootballPredictions.net** : aucun flux/API public officiellement documenté et autorisé n'a été validé pendant cet audit. Ne pas prétendre que le site est intégré.

Conclusion : **aucun fournisseur examiné ne satisfait actuellement les trois exigences à la fois : gratuit, couverture assez large, et absences/compositions documentées**. Il est plus fiable de conserver ces facteurs comme « non vérifiés » que d'ajouter une source étroite ou de fabriquer des données.

### Conditions avant toute future intégration

1. Confirmer l'existence d'un plan réellement gratuit et ses limites de compétitions/appels.
2. Confirmer explicitement les champs blessures, suspensions et compositions dans ce plan.
3. Vérifier les conditions d'utilisation, l'attribution requise et les droits d'usage dans ELVYS.
4. Tester la couverture réelle des compétitions suivies par Open Matchday.
5. Enregistrer la date de mise à jour et la provenance de chaque absence ; distinguer « absent confirmé », « incertain » et « information inconnue ».
6. Ne jamais réduire ou augmenter les buts attendus sur la base d'une absence non confirmée.

Références publiques consultées :
- https://www.football-data.org/coverage
- https://www.football-data.org/pricing
- https://www.sportmonks.com/football-api/free-plan/
- https://www.api-football.com/documentation-v3
- https://www.forebet.com/en/terms-of-use
- https://www.bettingclosed.com/disclaimer
