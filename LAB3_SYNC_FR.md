# Laboratoire 3 — Analyseurs synchrones et traitement par lots

Bloc intermédiaire de l'étape A, après `jobs.py` et `job_runner.py`.

## Pourquoi un processus par tâche ?

Un analyseur synchrone calcule sans rendre la main à l'event loop. Nous le lançons dans
un processus Python distinct avec le même interpréteur (`sys.executable`). Le parent
reste disponible pour gérer la file, les annulations et les échéances. À l'annulation,
il termine le processus, attend sa fin et, si nécessaire, demande son arrêt forcé.
Le slot du runner reste occupé pendant ce nettoyage.

Un processus neuf par analyse coûte du temps. Ce choix privilégie ici l'isolation et
l'arrêt individuel d'un adaptateur bloqué. Il ne démontre pas un gain de performances.
Les comparaisons séquentiel/threads pour l'attente et séquentiel/processus pour le CPU
restent à effectuer avant de terminer l'étape A.

## Fonctionnement

1. Le service reçoit et valide une soumission, puis la conserve dans le dépôt mémoire.
2. Il crée une AnalysisJob avec le vrai hash de la soumission et de la configuration.
3. Il place une opération ProcessAnalysis dans le runner, sans la lancer immédiatement.
4. Le worker démarre `python -m school_lab.analysis_child` sans shell.
5. Le parent transmet les données en JSON via stdin ; le fils reconstruit et valide les données.
6. Le fils appelle `analyze_submission` du laboratoire 1 et renvoie le rapport en JSON.
7. Le parent reconstruit AnalysisReport et contrôle identifiants, empreintes et preuves.
8. Le runner enregistre le résultat en mémoire ; le CLI exporte l'état final et le rapport.

Le code étudiant reste du texte : aucun `exec` ni `eval` du code soumis.
Le processus est une isolation d'exécution, pas une sandbox de sécurité pour des plugins hostiles.
Les analyseurs disponibles sont les trois analyseurs intégrés : length, template, ai_declaration.
Les changements de registre effectués seulement dans la mémoire du parent ne sont pas transmis au fils.

La fonction `analyzer_config_hash` décrit les configurations actuelles des trois analyseurs.
Un test compare ces hashes avec les rapports réellement produits. Si un analyseur change ses
règles, il faudra mettre à jour cette description et sa version de manière cohérente.

## CLI

```powershell
.\.venv\Scripts\python.exe -m school_lab.jobs_cli submissions.jsonl --assignments assignments.json --assignment-id assignment-01 --analyzer length --analyzer template --analyzer ai_declaration --concurrency 3 --queue-limit 20 --timeout 30 --output jobs_results.jsonl
```

Chaque ligne de sortie contient `job`, `error_code` et `report` (ou null en cas d'échec).
Le résumé JSON est sur stdout et les diagnostics sur stderr. Codes de sortie :
0 succès complet, 1 erreurs partielles, 2 erreur de configuration ou fichier, 130 interruption.
Un fichier de résultat existant est protégé : le CLI refuse de l'écraser.

Le CLI applique une attente lorsque la file est pleine : il écrit le plus ancien résultat
attendu, puis réessaie la mise en file. Le runner conserve son refus explicite `queue_full`.
Les doublons identiques ne relancent pas l'analyse et les conflits sont signalés.
Une ligne incorrecte n'empêche pas de traiter les suivantes.

## Annulation, délais et limites

Le délai couvre démarrage du processus, transfert et analyse, à compter de la prise en charge
par le worker (pas l'attente en file). Le nettoyage peut dépasser ce délai.
Les tests de blocage attendent le signal READY du fils avant de demander l'annulation.
Ils vérifient que le processus a terminé, pas seulement que le statut a changé.
Un test utilise une échéance réelle de cinq secondes et peut donc prendre quelques secondes.

Le fils est limité aux analyseurs de confiance, sans sous-processus descendants. La suppression
d'un arbre de processus arbitraire n'est pas assurée. Le volume des entrées/rapports et l'historique
mémoire ne sont pas plafonnés globalement. La charge visée est un lot pédagogique fini.

Ce bloc ne contient pas SQLite : les fichiers JSONL exportent les résultats mais ne constituent
pas une base transactionnelle ni un mécanisme de reprise. L'atomicité succès/rapport et
l'idempotency_key durable seront réalisés à l'étape B.
Les statuts restent notre convention locale en l'absence du mémo commun du professeur.

## Vérification effectuée

Sept nouveaux tests réussis sous Linux avec Python 3.12 : parité des trois analyseurs,
annulation et arrêt d'un processus bloqué, timeout et arrêt, fermeture du contexte,
erreur suivie d'un succès, refus d'une mauvaise configuration du rapport,
CLI avec doublon/conflit/JSON invalide et protection du fichier existant.
La copie locale a passé 132 tests (114 antérieurs + 11 runner + 7 nouveaux).
Les 7 tests `test_jobs` créés sur Windows n'étaient pas dans cette copie :
la suite Windows attendue est donc 139 tests. Aucun résultat Windows n'est encore affirmé.

## Vocabulaire

| Russe | Français | Anglais |
|---|---|---|
| Дочерний процесс | Processus enfant | Child process |
| Завершение | Fin / arrêt | Termination |
| Ожидание | Attente | Waiting |
| Отчёт | Rapport | Report |
| Пакетная обработка | Traitement par lots | Batch processing |
