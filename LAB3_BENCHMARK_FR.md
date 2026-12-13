# Laboratoire 3 — Mesures de l'étape A

Le module `school_lab.execution_benchmark` compare deux paires de modes :

| Charge | Référence | Mode concurrent |
|---|---|---|
| Attente d'une source simulée par sleep | Séquentiel | ThreadPoolExecutor |
| Préparation AST du laboratoire 2, sans cache | Séquentiel | ProcessPoolExecutor |

Valeurs par défaut : 20 tâches, 3 workers, 3 répétitions, 40 ms d'attente par tâche I/O,
30 préparations AST par tâche CPU. Une tâche CPU analyse une fonction synthétique
avec 16 instructions arithmétiques ; elle ne l'exécute jamais.

Chaque dixième tâche a un résultat d'erreur contrôlé : 2 sur 20 dans chaque mesure.
Ces erreurs sont intentionnelles, identiques dans tous les modes. Une erreur imprévue du
benchmark interrompt l'expérience ; elle n'est pas transformée en résultat attendu.
Les vrais cas d'exception, annulation et timeout sont testés par test_job_runner et test_analysis_process.

## Ce qui est mesuré

- Wall time : temps réellement écoulé, création et fermeture des pools comprises.
- Throughput completed : toutes les tâches terminées divisées par le temps.
- Throughput successful : seules les tâches réussies divisées par le temps.
- Nombre de succès et d'erreurs.
- SHA-256 de tous les résultats ordonnés, y compris empreintes des caractéristiques
  et de leurs positions d'origine pour la charge CPU.

Les entrées restent identiques. L'ordre des modes alterne entre répétitions. Un nouveau
pool est créé à chaque mesure. Le mode de lancement des processus est spawn, sur Linux
comme sur Windows. Le programme refuse de publier des mesures dont les résultats diffèrent.
Les médianes réduisent l'influence d'une mesure isolée ; les mesures brutes sont conservées.

Speedup = médiane du temps séquentiel / médiane du temps concurrent.
1,5 signifie un temps séquentiel 1,5 fois plus long. 0,8 signifie que le concurrent est plus lent.
Un gain n'est pas exigé. Ne pas modifier les données pour cacher une absence de gain.

## Distinction importante avec notre exécuteur

Ces mesures portent sur les pools concurrent.futures et n'incluent pas le pipeline complet
JSONL/validation/runner/export. `jobs_cli` utilise un processus neuf par analyse, pour pouvoir
arrêter cette analyse indépendamment. Un pool amortit le démarrage mais une annulation de
Future ne tue pas une fonction déjà démarrée. Nous ne présentons donc pas le speedup du pool
comme celui de jobs_cli. C'est une comparaison des modèles de concurrence sur une charge précise.

Les pools soumettent ici un lot fini de 20 tâches ; ce benchmark n'est pas le test de la file bornée.
Aucune promesse de consommation mémoire constante ou de performance réseau réelle n'est faite.

## Exécution

```powershell
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m unittest -v test_execution_benchmark
.\.venv\Scripts\python.exe -m school_lab.execution_benchmark --output-dir results/lab3_measurements_windows --jobs 20 --workers 3 --repeats 3 --cpu-iterations 30 --delay 0.04
```

Le dossier de sortie doit être nouveau. Deux fichiers sont produits :
- `measurements.json` : paramètres, environnement, empreintes des modules, mesures brutes et synthèse.
- `MEASUREMENTS_RU.md` : annexe de mesures en russe, générée uniquement à partir des résultats réels.

Garder le PC dans des conditions ordinaires, fermer les applications lourdes si possible,
et noter toute condition particulière. Ne pas comparer directement ces temps avec ceux d'une autre machine.
Les lignes de progression indiquent la charge, la répétition et le mode en cours.

## Vérification

Six tests ajoutés : déterminisme et erreurs contrôlées, parité threads, parité de vrais
processus spawn pour l'AST, calcul du throughput, paramètres incorrects, mode inconnu.
Tests ciblés réussis sous Linux. Sur Windows, la suite attendue passe de 139 à 145 tests.

Après réception des mesures Windows : interpréter les résultats, compléter la documentation
et AI_USAGE, puis enregistrer le jalon `lab-3-stage-a`. SQLite et l'idempotence restent à l'étape B.
