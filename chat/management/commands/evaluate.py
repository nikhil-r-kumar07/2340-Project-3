# python manage.py evaluate
# asks every question in data/eval_questions.json through our real pipeline,
# it grades each answer and prints a report
# it fails if accuracy is below the min accuracy
import json

from django.core.management.base import BaseCommand, CommandError

from chat import evaluation


class Command(BaseCommand):
    help = "Test answer accuracy against a set of known Medicare questions."

    def add_arguments(self, parser):
        parser.add_argument("--cases", help="Path to a golden-set JSON file.")
        parser.add_argument(
            "--min-accuracy", type=float, default=0.8,
            help="Fail if fewer than this fraction of cases pass (default 0.8).",
        )
        parser.add_argument("--only", action="append", default=[],
                            help="Run only this case id (repeatable).")
        parser.add_argument("--json", dest="json_path",
                            help="Also save the full results to this JSON file.")
        parser.add_argument("--delay", type=float, default=0,help="Seconds to wait between questions (avoids API rate limits).")
    #loading and running
    def handle(self, *args, **options):
        try:
            cases = evaluation.load_cases(options["cases"])
        except (OSError, ValueError) as error:
            raise CommandError(f"Could not load test questions: {error}")

        if options["only"]:
            cases = [c for c in cases if c["id"] in options["only"]]
            if not cases:
                raise CommandError("No case matches --only.")

        results = evaluation.run_evaluation(cases, delay = options["delay"])
        #printing the report
        for result in results:
            if result.passed:
                self.stdout.write(self.style.SUCCESS(f"PASS  {result.case_id}"))
                continue
            self.stdout.write(self.style.ERROR(f"FAIL  {result.case_id}"))
            self.stdout.write(f"      Q: {result.question}")
            if result.error:
                self.stdout.write(f"      error: {result.error}")
            for problem in result.problems:
                self.stdout.write(f"      - {problem}")
            if result.answer:
                self.stdout.write(f"      A: {result.answer[:300]}")
        #summary and saving. shows pass vs fail decision
        summary = evaluation.summarize(results)
        self.stdout.write(
            f"\n{summary['passed']}/{summary['total']} passed "
            f"(accuracy {summary['accuracy']:.0%}, "
            f"retrieval hit rate {summary['retrieval_hit_rate']:.0%})"
        )

        if options["json_path"]:
            with open(options["json_path"], "w", encoding="utf-8") as f:
                json.dump({
                    "summary": summary,
                    "results": [{**vars(r), "passed": r.passed} for r in results],
                }, f, indent=2)

        if summary["accuracy"] < options["min_accuracy"]:
            raise CommandError(
                f"Accuracy {summary['accuracy']:.0%} is below the "
                f"required {options['min_accuracy']:.0%}."
            )