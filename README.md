# Лабораторные работы по Python: 1–4

Автор: Эммануэль Камате. Группа: M80-103CB-26.

## Лабораторная работа 1

Приём учебных работ и расширяемые анализаторы.
Отчёт: [REPORT_RU.md](REPORT_RU.md).

## Лабораторная работа 2

Сравнение решений, оценка качества и измерения производительности.
Методы: [LAB2_METHODS_RU.md](LAB2_METHODS_RU.md).
Отчёт Windows: [REPORT_LAB2_RU.md](results/lab2_windows_20261120-053448/REPORT_LAB2_RU.md).
Справочный отчёт Linux: [REPORT_LAB2_RU.md](results/lab2_reference_linux/REPORT_LAB2_RU.md).

## Лабораторная работа 3

Исполнение заданий, состояние и хранение результатов.
Отчёт этапа A: [REPORT_LAB3_STAGE_A_RU.md](REPORT_LAB3_STAGE_A_RU.md).
Инструкции: [LAB3_EXECUTOR_RU.md](LAB3_EXECUTOR_RU.md), [LAB3_SYNC_RU.md](LAB3_SYNC_RU.md), [LAB3_STAGE_B_RU.md](LAB3_STAGE_B_RU.md), [LAB3_BENCHMARK_RU.md](LAB3_BENCHMARK_RU.md).

## Лабораторная работа 4

Надёжность, восстановление после ошибок и решения преподавателя.
Руководство: [LAB4_RUNBOOK_RU.md](LAB4_RUNBOOK_RU.md).

## Установка и проверка

В Windows PowerShell из корня проекта:

```powershell
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m unittest discover -v
