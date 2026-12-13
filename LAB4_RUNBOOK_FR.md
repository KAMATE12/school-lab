# Laboratoire 4 — guide de lancement et de vérification

Ce guide complète le projet du laboratoire 3. Il décrit le prototype **Python Core** : journal SQLite, reprises bornées, diagnostic sans contenu de devoir, décision enseignante séparée et lecture du rapport par l’étudiant propriétaire.

## Installer la mise à jour

Depuis PowerShell, dans le dossier `school-lab-final`, décompressez l’archive mise à jour à la racine du projet, puis réinstallez le paquet :

```powershell
Expand-Archive -LiteralPath "$HOME\Downloads\lab4-stage-a-update.zip" -DestinationPath . -Force
Set-Location "$HOME\Projects\school-lab\school-lab-final"
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m unittest discover -v
```

Les commandes supposent que l’environnement `.venv` du laboratoire 3 existe déjà. Les résultats des tests doivent finir par `OK`.

## Que fait la reprise ?

Les erreurs de schéma, d’entrée ou d’analyse invalide sont permanentes. Les codes explicitement temporaires (`dependency_unavailable`, `database_busy`, `temporary_io`, `timeout`) peuvent être réessayés, avec `max_attempts` fini, délai exponentiel plafonné et jitter. Les tests injectent la fonction de sommeil et la valeur aléatoire : ils restent rapides et reproductibles.

Une tentative et le job sont inscrits dans SQLite. Au redémarrage, un job resté `queued` ou `running` devient `failed` avec `interrupted_on_restart`; son historique reste consultable. Pour retenter ce travail après un crash avant l’enregistrement, le CLI crée un nouvel essai avec une nouvelle clé d’idempotence. Si le résultat a déjà été validé en base mais que l’accusé de réception a été perdu, la même clé renvoie le job et l’unique rapport déjà stockés.

L’enregistrement du rapport canonique, le passage du job à `succeeded` et la clôture de la tentative réussie sont atomiques. Une contrainte SQLite garantit au plus un rapport par job.

## Démonstration locale

```powershell
$db = Join-Path $env:TEMP "school-lab4-demo.sqlite3"
Remove-Item $db -ErrorAction SilentlyContinue
.\.venv\Scripts\school-lab-jobs.exe --database $db submit .\submissions.jsonl
```

L’import doit donner 12 travaux acceptés et aucune erreur. Pour analyser `sub-001` :

```powershell
$result = .\.venv\Scripts\school-lab-jobs.exe --database $db analyze sub-001 `
  --assignments .\assignments.json --assignment-id assignment-01 `
  --analyzer length --idempotency-key lab4-sub001-length-v1
$result
$job = $result | ConvertFrom-Json
```

Répétez la commande `analyze` avec **la même clé** : le résultat doit afficher `duplicate: true` et le même `job_id`. Affichez ensuite l’état, le rapport et le diagnostic :

```powershell
.\.venv\Scripts\school-lab-jobs.exe --database $db status $job.job_id
.\.venv\Scripts\school-lab-jobs.exe --database $db report $job.job_id
.\.venv\Scripts\school-lab-jobs.exe --database $db diagnostics
```

Le professeur enregistre une décision distincte du rapport d’analyse :

```powershell
.\.venv\Scripts\school-lab-jobs.exe --database $db decision $job.job_id `
  --teacher-id teacher-demo --outcome needs_clarification `
  --rationale "Demander une explication sur la condition du filtre."
```

Les valeurs autorisées pour `--outcome` sont `no_issue`, `needs_clarification` et `policy_violation`. Cette dernière exige une justification non vide. Deux décisions restent conservées comme historique.

L’étudiant lit son rapport et les décisions liées avec son identifiant :

```powershell
.\.venv\Scripts\school-lab-jobs.exe --database $db student-report $job.job_id `
  --student-id student-001
```

Un autre `student_id` reçoit `forbidden`. Dans ce prototype CLI, l’identifiant fourni n’est pas une authentification : un vrai déploiement doit vérifier l’identité avec un système d’accès externe.

## Plugin et journalisation

Le contrat de plugin est `analyzer_id`, `analyzer_version` et `analyze(submission, context)`. Enregistrez la fabrique avec `register_analyzer`, puis exécutez-la via `analyze_submission`; les tests vérifient une implémentation valide, le rejet d’une implémentation invalide et qu’un plugin fautif ne modifie pas la soumission suivante.

Les événements JSON sur stderr contiennent `correlation_id`, `job_id`, `attempt_no`, `status`, `duration_ms`, `error_code` et `analyzer_version`. Le sérialiseur de journal rejette les champs supplémentaires : le code soumis, les jetons et les secrets ne doivent jamais y être ajoutés.

## Sauvegarder et restaurer SQLite

Arrêtez les processus utilisant la base avant copie. Sauvegarde simple :

```powershell
Copy-Item $db "$db.bak"
```

Restauration après fermeture du CLI :

```powershell
Copy-Item "$db.bak" $db -Force
.\.venv\Scripts\school-lab-jobs.exe --database $db diagnostics
```

Pour une base active, utilisez plutôt l’API de sauvegarde SQLite (`Connection.backup`) ; une simple copie de fichier n’est pas garantie cohérente pendant une écriture.

## Vérification indépendante obligatoire

Demandez à un camarade ou au professeur de suivre les étapes d’installation et la démonstration sur un ordinateur propre, sans réutiliser `.venv`. Ajoutez ensuite à `RELEASE_CHECK.md` la date, le système et la version Python, les commandes réellement saisies, les sorties principales et les éventuels écarts. Ne prétendez pas que cette vérification a réussi avant d’avoir reçu et consigné son résultat.

## Limites déclarées

Prototype local à un seul processus/worker, avec SQLite ; pas de déploiement multi-instance ni de reprise automatique des travaux interrompus. Le champ `student_id` fourni au CLI ne constitue pas une authentification. Aucun code étudiant n’est exécuté dans un bac à sable. Les analyses donnent des indices de revue, pas une preuve d’auteur ni une sanction automatique. Le backup par copie suppose une base fermée.
