# Laboratoire 3 — Exécuteur asynchrone, bloc intermédiaire

Ce bloc complète `jobs.py` déjà installé. Il ne remplace aucun fichier des laboratoires 1 et 2.
Les six états restent un choix local documenté : le mémo cité par le professeur manque
aux documents fournis. Ce bloc ne clôt pas l'étape A.

## Utilisation

- `async with AsyncJobRunner(concurrency_limit=3, queue_limit=20)` ouvre trois workers.
- `enqueue(job, operation, timeout=30)` enregistre une fabrique d'opération sans l'appeler.
  Passer `operation`, pas `operation()`. Le worker l'appelle après avoir pris la tâche.
- `await runner.wait(job_id)` attend la fin d'une tâche et renvoie `JobExecution`.
- `runner.cancel(job_id)` retire une tâche en attente ou demande l'annulation de l'opération active.
  Pour observer son état final, attendre ensuite `runner.wait(job_id)`.
- `get(job_id)` consulte le dernier instantané ; une ancienne référence reste inchangée.
- La sortie du contexte annule les tâches encore présentes et attend leur nettoyage.
  Attendre les tâches dans le contexte pour les laisser se terminer normalement.

## Bornes et erreurs

`queue_limit` borne les tâches en attente, `concurrency_limit` les opérations actives.
Un dépôt en rafale sans `await` remplit la file avant que les workers puissent s'exécuter.
Le scénario soumet 20 tâches avec une file de capacité 20 et une concurrence de 3.
Lorsque les trois premières sont bloquées sur un événement, il en reste 17 en attente.
La 21e soumission immédiate est refusée avec `QueueCapacityError`, code `queue_full`.
Le runner ne modifie ni ne supprime les soumissions : leur dépôt demeure séparé.
L'intégration de cette garantie avec le service de réception reste à tester au prochain bloc.

Politique **collect-errors** : une erreur ordinaire devient `failed` pour sa tâche ; les autres continuent.
Une erreur `TimeoutError` provenant de l'adaptateur lui-même ne doit pas être confondue avec
l'expiration du délai du runner. Les tests couvrent les deux cas.
L'annulation de l'opération traverse `_execute` sous forme de `CancelledError` ; le worker
la traite à la frontière de gestion d'une tâche pour rester disponible. L'annulation du
worker lui-même est propagée. L'annulation de l'appelant du contexte est aussi propagée
après nettoyage. Annuler seulement un appel à `wait()` n'annule pas l'analyse.

## Limites précises de ce bloc

- Opérations **asynchrones coopératives** uniquement : elles doivent rendre la main avec
  `await`, laisser se propager `CancelledError` et terminer leur nettoyage.
- Le délai commence au démarrage, pas lors de l'entrée dans la file. Il déclenche une
  annulation ; le nettoyage peut dépasser ce délai. Ce n'est pas une limite de temps absolue.
- Une boucle CPU sans `await`, `time.sleep()` dans le thread du loop ou une opération qui
  ignore l'annulation peut bloquer l'arrêt. Ne pas brancher directement les analyseurs synchrones.
  Leur adaptation et l'isolation nécessaire seront réalisées dans le bloc suivant.
- Ni `asyncio` ni une demande d'annulation d'une future ne tuent automatiquement un thread.
- Historique et résultats en mémoire : la file est bornée, mais pas le total d'historique accumulé.
  Un runner est destiné ici à un lot fini. Aucun stockage durable ni idempotence métier à ce stade.
- Résultat générique `object` pour tester l'ordonnancement ; le service d'analyse validera les
  vrais `AnalysisReport`. Un succès du runner n'est pas encore une transaction SQLite.
- Utilisation dans un seul event loop ; aucune interface utilisable directement depuis un autre thread.

## Tests et démonstration

```powershell
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m unittest -v test_job_runner
.\.venv\Scripts\python.exe explore_job_runner.py
.\.venv\Scripts\python.exe -m unittest discover -v
```

11 tests ajoutés : limite 20/3, débordement, annulation avant et pendant l'exécution,
timeout, erreur d'adaptateur et continuation, distinction des deux Timeouts,
fermeture, propagation de l'annulation de l'appelant, annulation d'un simple observateur,
paramètres invalides et identifiant de tâche répété.
Événements contrôlés, aucun délai aléatoire. Le test de timeout utilise une vraie échéance,
avec une attente maximale de secours sans assertion de durée exacte.
Tests ciblés réussis sous Linux / Python 3.12 avant livraison. Validation Windows requise.

## Logique de l'exemple

`async def` définit une opération qui peut suspendre son exécution.
`asyncio.Event` est un signal : `wait()` attend et `set()` libère les attentes.
Les trois premières opérations attendent le même signal, ce qui permet de mesurer exactement
la limite active. `release.set()` permet ensuite de terminer les vingt opérations.
`asyncio.gather` attend tous les observateurs des tâches.
Le second scénario attend le signal de démarrage avant de demander l'annulation : il teste
ainsi une véritable annulation pendant le traitement et vérifie le passage dans `finally`.

## Vocabulaire

| Russe | Français | Anglais |
|---|---|---|
| Очередь | File d'attente | Queue |
| Ограничение | Limite | Limit |
| Отмена | Annulation | Cancellation |
| Ожидание | Attente | Waiting |
| Очистка ресурсов | Libération des ressources | Resource cleanup |

## Travail restant pour l'étape A

Adaptateur des analyseurs synchrones, essais de blocage et arrêt adaptés à ce modèle,
CLI de traitement d'un lot réel, mesures séquentiel/threads pour l'attente et
séquentiel/processus pour le CPU, puis documentation et tag `lab-3-stage-a`.
SQLite, historique durable et idempotence appartiennent à l'étape B.
