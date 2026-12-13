# Laboratoire 3 — Étape B : stockage durable et CLI

**Emmanuel Kamate · M80-103CB-26 · Python Core**

## Résultat

L’étape B ajoute un dépôt SQLite pour conserver les soumissions, les tentatives d’analyse et les rapports entre plusieurs processus CLI. La bibliothèque `sqlite3` provient de la bibliothèque standard Python. Le code remis par un étudiant reste une donnée : il n’est pas exécuté.

## Tables et invariants

- `submissions` garde une seule version par `submission_id` et son SHA-256. Une soumission identique est un doublon ; un contenu différent sous le même identifiant est refusé.
- `jobs` conserve l’analyseur, le hash de configuration, la clé d’idempotence, le numéro de tentative, l’état et les horodatages UTC.
- `reports` lie au plus un rapport canonique à un job (`UNIQUE(job_id)`).
- La création du rapport et le passage du job à `succeeded` ont lieu dans la même transaction SQLite. Si l’insertion du rapport échoue, la transaction annule aussi le changement d’état.
- Une clé d’idempotence répétée pour la même soumission, le même analyseur et la même configuration renvoie le job existant. Réutiliser la clé pour une autre charge donne `conflict`.
- À l’ouverture du CLI, les jobs encore `queued` ou `running` sont marqués `failed` avec `interrupted_on_restart`. Une nouvelle tentative garde l’historique et reçoit le numéro suivant, avec une nouvelle clé.

## Commandes PowerShell

À exécuter depuis la racine du projet. Une base de démonstration distincte est créée dans `results`.

```powershell
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe -m school_lab.jobs_persistent_cli --help
.\.venv\Scripts\python.exe -m school_lab.jobs_persistent_cli --database .\results\lab3_jobs.sqlite submit .\submissions.jsonl
.\.venv\Scripts\python.exe -m school_lab.jobs_persistent_cli --database .\results\lab3_jobs.sqlite analyze sub-001 --assignments .\assignments.json --assignment-id assignment-01 --analyzer length --idempotency-key demo-sub001-length-v1
```

La commande `analyze` affiche le `job_id`. Réutiliser exactement la même commande avec la même clé affiche le même job sans refaire l’analyse. Pour consulter les résultats, remplacer `<job_id>` par l’identifiant affiché :

```powershell
.\.venv\Scripts\python.exe -m school_lab.jobs_persistent_cli --database .\results\lab3_jobs.sqlite status YOUR_JOB_ID
.\.venv\Scripts\python.exe -m school_lab.jobs_persistent_cli --database .\results\lab3_jobs.sqlite report YOUR_JOB_ID
```

Après fermeture et réouverture du terminal, les mêmes commandes lisent la même base. Pour tester une nouvelle tentative après une erreur, fournir une nouvelle clé d’idempotence.

## Vérifications et limites

Les tests vérifient la persistance après réouverture, les doublons et conflits de version, les clés d’idempotence, le numéro de nouvelle tentative, la récupération d’un job interrompu et le rollback atomique lorsqu’une insertion de rapport est rejetée.

Le CLI Python Core est synchrone et destiné à une utilisation locale par un étudiant ou un enseignant. La base ne fournit pas de contrôle d’accès multi-utilisateur, de serveur HTTP ou de queue distribuée. SQLite et la couche d’exécution de l’étape A satisfont ici la trajectoire Python Core ; ce n’est pas une affirmation de préparation à la production.

## Commentaires du code

Les nouveaux modules de code contiennent des commentaires ou docstrings en russe et en anglais. Les messages d’erreur servent au diagnostic technique ; ils ne rendent pas automatiquement une décision pédagogique.
