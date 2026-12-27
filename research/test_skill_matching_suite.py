"""Comprehensive unit tests for the isolated AND/OR skill requirement validation prototype."""
import unittest

from test_skill_matching import (
    MAX_NESTING_DEPTH,
    AndNode,
    MalformedRequirementError,
    OrNode,
    SkillNode,
    parse_requirement,
    validate_skill_matching,
)


class SkillMatchingValidationTests(unittest.TestCase):
    # --- Preserve existing 4 edge-case prototype tests ---
    def test_01_case_insensitive_matching(self):
        res = validate_skill_matching(["Python", "FastAPI"], [], ["python", "FASTAPI"])
        self.assertEqual(res["matched_required_skills"], ["Python", "FastAPI"])
        self.assertEqual(res["missing_required_skills"], [])

    def test_02_duplicate_candidate_skills(self):
        res = validate_skill_matching(["Python"], [], ["Python", "python", "PYTHON"])
        self.assertEqual(res["matched_required_skills"], ["Python"])
        self.assertEqual(res["normalized_candidate_skills"], ["python"])

    def test_03_skill_aliases(self):
        res = validate_skill_matching(
            ["PostgreSQL", "REST APIs"],
            ["RESTful API"],
            ["Postgres", "REST API"],
        )
        self.assertEqual(res["matched_required_skills"], ["PostgreSQL", "REST APIs"])
        self.assertEqual(res["matched_preferred_skills"], ["RESTful API"])

    def test_04_required_and_preferred_separation(self):
        res = validate_skill_matching(["Python", "AWS"], ["Docker", "Redis"], ["Python", "Docker"])
        self.assertEqual(res["matched_required_skills"], ["Python"])
        self.assertEqual(res["missing_required_skills"], ["AWS"])
        self.assertEqual(res["matched_preferred_skills"], ["Docker"])
        self.assertEqual(res["missing_preferred_skills"], ["Redis"])

    # --- AND / OR / Nested / Parentheses ---
    def test_05_or_conditions(self):
        for cand, exp_match in [
            (["FastAPI"], True),
            (["Django"], True),
            (["Flask"], False),
            ([], False),
        ]:
            with self.subTest(candidate=cand):
                res = validate_skill_matching(["Django OR FastAPI"], [], cand)
                if exp_match:
                    self.assertEqual(res["matched_required_skills"], ["Django OR FastAPI"])
                    self.assertEqual(res["missing_required_skills"], [])
                else:
                    self.assertEqual(res["matched_required_skills"], [])
                    self.assertEqual(res["missing_required_skills"], ["Django OR FastAPI"])

    def test_06_and_conditions(self):
        r_fail = validate_skill_matching(["Python AND SQL"], [], ["Python"])
        self.assertEqual(r_fail["matched_required_skills"], [])
        self.assertEqual(r_fail["missing_required_skills"], ["Python AND SQL"])
        exp = r_fail["requirement_explanations"]["required"][0]
        self.assertEqual(exp["expression_type"], "AND")
        self.assertEqual(exp["satisfied_by"], ["Python"])
        self.assertEqual(exp["missing_components"], ["SQL"])

        r_ok = validate_skill_matching(["Python AND SQL"], [], ["Python", "SQL"])
        self.assertEqual(r_ok["matched_required_skills"], ["Python AND SQL"])
        self.assertEqual(r_ok["missing_required_skills"], [])

    def test_07_nested_and_or_with_parentheses_and_precedence(self):
        # Explicit parentheses
        r1 = validate_skill_matching(["Python AND (Django OR FastAPI)"], [], ["Python", "FastAPI"])
        self.assertEqual(r1["matched_required_skills"], ["Python AND (Django OR FastAPI)"])

        r2 = validate_skill_matching(["Python AND (Django OR FastAPI)"], [], ["Python"])
        self.assertEqual(r2["missing_required_skills"], ["Python AND (Django OR FastAPI)"])
        self.assertEqual(r2["requirement_explanations"]["required"][0]["expression_type"], "MIXED")

        # Precedence without parentheses: Python AND AWS OR GCP == (Python AND AWS) OR GCP
        r3 = validate_skill_matching(["Python AND AWS OR GCP"], [], ["GCP"])
        self.assertEqual(r3["matched_required_skills"], ["Python AND AWS OR GCP"])

        # Contrasting parenthesized version: Python AND (AWS OR GCP) fails with GCP alone!
        r4 = validate_skill_matching(["Python AND (AWS OR GCP)"], [], ["GCP"])
        self.assertEqual(r4["missing_required_skills"], ["Python AND (AWS OR GCP)"])

        # Deeply nested parentheses + aliases
        nested = "(Postgres OR MySQL) AND (RESTful API OR GraphQL)"
        r5 = validate_skill_matching([nested], [], ["Postgres", "REST API"])
        self.assertEqual(r5["matched_required_skills"], [nested])

    def test_08_expected_prompt_example(self):
        res = validate_skill_matching(
            ["Python", "Django OR FastAPI", "AWS AND Docker"],
            ["Redis", "Kubernetes OR Terraform"],
            ["Python", "FastAPI", "AWS", "Docker", "Terraform"],
        )
        self.assertEqual(res["matched_required_skills"], ["Python", "Django OR FastAPI", "AWS AND Docker"])
        self.assertEqual(res["missing_required_skills"], [])
        self.assertEqual(res["matched_preferred_skills"], ["Kubernetes OR Terraform"])
        self.assertEqual(res["missing_preferred_skills"], ["Redis"])
        self.assertNotIn("match_score", res)

    def test_09_empty_inputs_and_whitespace_variations(self):
        empty_all = validate_skill_matching([], [], [])
        self.assertEqual(empty_all["matched_required_skills"], [])
        self.assertEqual(empty_all["missing_required_skills"], [])
        self.assertEqual(empty_all["matched_preferred_skills"], [])
        self.assertEqual(empty_all["missing_preferred_skills"], [])

        empty_cands = validate_skill_matching(["Python OR Go"], ["Docker"], [])
        self.assertEqual(empty_cands["missing_required_skills"], ["Python OR Go"])
        self.assertEqual(empty_cands["missing_preferred_skills"], ["Docker"])

        ws = validate_skill_matching(
            ["  Python   AND   (  REST   API   OR   GraphQL )  "],
            [],
            ["  python  ", "  restful   api  "],
        )
        self.assertEqual(len(ws["matched_required_skills"]), 1)

    def test_10_duplicate_requirements_and_no_false_fuzzy_matches(self):
        # Duplicate requirements in same category (verbatim + alias + commutative OR) deduplicated
        res = validate_skill_matching(
            ["Python", "python", "Postgres", "PostgreSQL", "Django OR FastAPI", "FastAPI OR Django"],
            ["Docker", "  docker  "],
            ["Python", "FastAPI"],
        )
        self.assertEqual(res["matched_required_skills"], ["Python", "Django OR FastAPI"])
        self.assertEqual(res["missing_required_skills"], ["Postgres"])
        self.assertEqual(res["missing_preferred_skills"], ["Docker"])

        # Strict exact/alias matching only: Java != JavaScript, C != C++, React != React Native
        no_fuzzy = validate_skill_matching(
            ["JavaScript", "C++", "React Native"],
            [],
            ["Java", "C", "React"],
        )
        self.assertEqual(no_fuzzy["matched_required_skills"], [])
        self.assertEqual(no_fuzzy["missing_required_skills"], ["JavaScript", "C++", "React Native"])

    def test_11_malformed_expressions_and_unsupported_operators(self):
        bad_expressions = [
            "",
            "   ",
            "AND Python",
            "Python AND",
            "Python OR",
            "OR SQL",
            "Python AND OR SQL",
            "()",
            "(Python OR Django",
            "Python OR Django)",
            "Python (Django)",
            "Python AND (Django OR )",
            "Python XOR SQL",
            "NOT Python",
            "Python NAND SQL",
            "Python && SQL",
            "Python || SQL",
            "Python & SQL",
            "Python | SQL",
            "!Python",
        ]
        for expr in bad_expressions:
            with self.subTest(expr=expr):
                with self.assertRaises(MalformedRequirementError):
                    validate_skill_matching([expr], [], ["Python", "SQL", "Django"])

        # Non-string element cleanly rejected
        with self.assertRaises(MalformedRequirementError):
            validate_skill_matching([None], [], ["Python"])  # type: ignore[list-item]

    # --- Adversarial audit & regression tests ---
    def test_12_realistic_punctuation_and_natural_language_skills(self):
        realistic = [
            "C++",
            "C#",
            "Node.js",
            "CI/CD",
            "ASP.NET",
            ".NET",
            "R&D",
            "Research and Development",
            "Objective-C",
            "F#",
        ]
        # Every skill must parse as a single SkillNode (including "R&D" and "Research and Development")
        for skill in realistic:
            with self.subTest(skill=skill):
                ast = parse_requirement(skill)
                self.assertIsInstance(ast, SkillNode)
                self.assertEqual(ast.raw, skill)

        res = validate_skill_matching(
            realistic,
            ["(C++ OR C#) AND (ASP.NET OR .NET)", "R&D OR Research and Development"],
            [s.lower() for s in realistic],
        )
        self.assertEqual(res["matched_required_skills"], realistic)
        self.assertEqual(res["missing_required_skills"], [])
        self.assertEqual(
            res["matched_preferred_skills"],
            ["(C++ OR C#) AND (ASP.NET OR .NET)", "R&D OR Research and Development"],
        )
        for item in res["requirement_explanations"]["required"]:
            self.assertEqual(item["expression_type"], "SINGLE")
            self.assertEqual(item["status"], "matched")

        # Regression: "Research and Development" must NOT falsely match ["Research", "Development"]
        no_false_split = validate_skill_matching(
            ["Research and Development"],
            [],
            ["Research", "Development"],
        )
        self.assertEqual(no_false_split["matched_required_skills"], [])
        self.assertEqual(no_false_split["missing_required_skills"], ["Research and Development"])

        # Legitimate words containing substrings "and"/"or" must never split
        substrings = validate_skill_matching(
            ["Android OR Oracle", "Command AND Fortran"],
            [],
            ["Android", "Command", "Fortran"],
        )
        self.assertEqual(substrings["matched_required_skills"], ["Android OR Oracle", "Command AND Fortran"])

    def test_13_logical_precedence_and_ast_structure(self):
        # Verify exact AST shapes for all 7 logical expressions
        self.assertEqual(
            parse_requirement("Python AND FastAPI"),
            AndNode(SkillNode("Python", "python"), SkillNode("FastAPI", "fastapi")),
        )
        self.assertEqual(
            parse_requirement("Django OR FastAPI"),
            OrNode(SkillNode("Django", "django"), SkillNode("FastAPI", "fastapi")),
        )
        self.assertEqual(
            parse_requirement("Python AND (Django OR FastAPI)"),
            AndNode(
                SkillNode("Python", "python"),
                OrNode(SkillNode("Django", "django"), SkillNode("FastAPI", "fastapi")),
            ),
        )
        self.assertEqual(
            parse_requirement("AWS OR Azure AND Docker"),
            OrNode(
                SkillNode("AWS", "aws"),
                AndNode(SkillNode("Azure", "azure"), SkillNode("Docker", "docker")),
            ),
        )
        self.assertEqual(
            parse_requirement("(AWS OR Azure) AND Docker"),
            AndNode(
                OrNode(SkillNode("AWS", "aws"), SkillNode("Azure", "azure")),
                SkillNode("Docker", "docker"),
            ),
        )
        self.assertEqual(
            parse_requirement("Python AND SQL AND PostgreSQL"),
            AndNode(
                AndNode(SkillNode("Python", "python"), SkillNode("SQL", "sql")),
                SkillNode("PostgreSQL", "postgresql"),
            ),
        )
        self.assertEqual(
            parse_requirement("Django OR FastAPI OR Flask"),
            OrNode(
                OrNode(SkillNode("Django", "django"), SkillNode("FastAPI", "fastapi")),
                SkillNode("Flask", "flask"),
            ),
        )

        # Precedence comparison: AWS alone satisfies AWS OR (Azure AND Docker), NOT (AWS OR Azure) AND Docker
        r_aws = validate_skill_matching(
            ["AWS OR Azure AND Docker", "(AWS OR Azure) AND Docker"],
            [],
            ["AWS"],
        )
        self.assertEqual(r_aws["matched_required_skills"], ["AWS OR Azure AND Docker"])
        self.assertEqual(r_aws["missing_required_skills"], ["(AWS OR Azure) AND Docker"])
        exp_miss = r_aws["requirement_explanations"]["required"][1]
        self.assertEqual(exp_miss["expression_type"], "MIXED")
        self.assertEqual(exp_miss["satisfied_by"], ["AWS"])
        self.assertEqual(exp_miss["missing_components"], ["Docker"])
        self.assertIn("found [AWS]", exp_miss["explanation"])

        # Regression: Failing OrNode with partially satisfied AND branch preserves partial match diagnostics
        r_azure = validate_skill_matching(["AWS OR Azure AND Docker"], [], ["Azure"])
        self.assertEqual(r_azure["missing_required_skills"], ["AWS OR Azure AND Docker"])
        exp_azure = r_azure["requirement_explanations"]["required"][0]
        self.assertEqual(exp_azure["satisfied_by"], ["Azure"])
        self.assertEqual(exp_azure["missing_components"], ["AWS", "Docker"])
        self.assertIn("found [Azure]", exp_azure["explanation"])

        # 3-way AND and 3-way OR checks
        r_three = validate_skill_matching(
            ["Python AND SQL AND PostgreSQL"],
            ["Django OR FastAPI OR Flask"],
            ["Python", "SQL", "Postgres", "Flask"],
        )
        self.assertEqual(r_three["matched_required_skills"], ["Python AND SQL AND PostgreSQL"])
        self.assertEqual(r_three["matched_preferred_skills"], ["Django OR FastAPI OR Flask"])

    def test_14_adversarial_parser_safety_and_excessive_nesting(self):
        adversarial_bad = [
            "",
            "\t\n  ",
            "(",
            ")",
            "()",
            "(   )",
            "((Python OR Django)",
            "(Python OR Django))",
            ")Python(",
            "(Python)(Django)",
            "AND",
            "OR",
            "Python AND AND SQL",
            "Python OR OR SQL",
            "Python AND OR SQL",
            "Python OR AND SQL",
            "(AND Python)",
            "(Python OR)",
            "Python AND ()",
            "() OR SQL",
            "Python XOR SQL",
            "python xor sql",
            "NOT Python",
            "not python",
            "Python NAND SQL",
            "Python NOR SQL",
            "Python XNOR SQL",
            "Python && SQL",
            "Python || SQL",
            "Python & SQL",
            "(&)",
            "&Python",
            "Python&",
            "Python | SQL",
            "Python|SQL",
            "!Python",
            "(!Python)",
            "Python AND !SQL",
            "(" * (MAX_NESTING_DEPTH + 1) + "Python" + ")" * (MAX_NESTING_DEPTH + 1),
            "(" * 500 + "Python" + ")" * 500,
        ]
        for expr in adversarial_bad:
            with self.subTest(expr=expr[:40]):
                with self.assertRaises(MalformedRequirementError):
                    validate_skill_matching([expr], [], ["Python", "SQL", "Django"])

        # Bare string must not silently split into characters ('P', 'y', ...)
        with self.assertRaises(MalformedRequirementError):
            validate_skill_matching("Python", [], ["Python"])
        with self.assertRaises(MalformedRequirementError):
            validate_skill_matching(["Python"], "Docker", ["Python"])
        with self.assertRaises(MalformedRequirementError):
            validate_skill_matching(["Python"], [], "Python")

        # Long flat chain evaluates iteratively without RecursionError
        flat_chain = " AND ".join(["Python"] * 250)
        res = validate_skill_matching([flat_chain], [], ["Python"])
        self.assertEqual(res["matched_required_skills"], [flat_chain])

    def test_15_adversarial_normalization_collisions_and_overlap(self):
        # Alias collisions in both candidates and requirements + idempotent AST deduplication
        res = validate_skill_matching(
            [
                "PostgreSQL",
                "  postgres  ",
                "Python AND Python",
                "Python",
                "REST API OR GraphQL",
                "GraphQL OR RESTful API",
            ],
            ["PostgreSQL", "Docker", "  docker  "],
            ["Postgres", "PostgreSQL", "REST API", "RESTful API", "  REST APIs  ", "Python"],
        )
        self.assertEqual(res["normalized_candidate_skills"], ["postgresql", "python", "rest apis"])
        self.assertEqual(
            res["matched_required_skills"],
            ["PostgreSQL", "Python AND Python", "REST API OR GraphQL"],
        )
        # Required and preferred overlap must stay strictly in their respective categories
        self.assertEqual(res["matched_preferred_skills"], ["PostgreSQL"])
        self.assertEqual(res["missing_preferred_skills"], ["Docker"])

        # Unrelated lookalike skills must NEVER fuzzy match
        lookalikes = validate_skill_matching(
            ["C", "C++", "C#", "Objective-C", "F#", "ASP.NET", ".NET", "SQL", "MySQL", "PostgreSQL", "Node.js", "Java", "JavaScript"],
            [],
            ["C", "F", ".NET", "SQL", "Java"],
        )
        self.assertEqual(lookalikes["matched_required_skills"], ["C", ".NET", "SQL", "Java"])
        self.assertEqual(
            lookalikes["missing_required_skills"],
            ["C++", "C#", "Objective-C", "F#", "ASP.NET", "MySQL", "PostgreSQL", "Node.js", "JavaScript"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
