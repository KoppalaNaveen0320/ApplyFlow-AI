
"""Standalone deterministic Skill Requirement Validation Engine (AND / OR / Nested Parentheses)."""

from dataclasses import dataclass
import json
import re
from typing import Dict, Iterable, List, Optional, Set, Tuple, Union


# Centralized extensible alias table (exact lowercase normalized keys -> canonical skill name)
SKILL_ALIASES: Dict[str, str] = {
    "postgres": "postgresql",
    "rest api": "rest apis",
    "restful api": "rest apis",
    # Stage 2.5.1 multi-domain exact single-skill aliases
    "scikit learn": "scikit-learn",
    "sklearn": "scikit-learn",
    "apache spark": "spark",
    "powerbi": "power bi",
    "argo cd": "argocd",
    "ms excel": "excel",
    "microsoft excel": "excel",
    "icd 10": "icd-10",
    "owasp top 10": "owasp",
    "threat intel": "threat intelligence",
    "intrusion detection": "ids",
    "intrusion detection system": "ids",
    "intrusion prevention": "ips",
    "intrusion prevention system": "ips",
}

UNSUPPORTED_WORD_OPERATORS = {"XOR", "NOT", "NAND", "NOR", "XNOR"}
MAX_NESTING_DEPTH = 32


class MalformedRequirementError(ValueError):
    """Raised when a logical skill requirement expression is syntactically invalid or uses unsupported operators."""


@dataclass(frozen=True)
class SkillNode:
    raw: str
    normalized: str


@dataclass(frozen=True)
class AndNode:
    left: "ExprNode"
    right: "ExprNode"


@dataclass(frozen=True)
class OrNode:
    left: "ExprNode"
    right: "ExprNode"


ExprNode = Union[SkillNode, AndNode, OrNode]


def normalize_skill(skill: str) -> str:
    """Case-insensitive, whitespace-normalized canonical skill name using exact alias mapping."""
    if not isinstance(skill, str):
        raise MalformedRequirementError(f"Skill must be a string, got {type(skill).__name__}.")
    cleaned = re.sub(r"\s+", " ", skill.strip().lower())
    return SKILL_ALIASES.get(cleaned, cleaned)


def _tokenize_requirement(expr: str) -> List[Tuple[str, str]]:
    """Tokenize a boolean skill expression into SKILL, OP('AND'|'OR'), LPAREN, RPAREN tokens."""
    if not isinstance(expr, str):
        raise MalformedRequirementError(f"Requirement must be a string, got {type(expr).__name__}.")
    text = expr.strip()
    if not text:
        raise MalformedRequirementError("Requirement expression cannot be empty.")

    # Reject symbolic boolean operators cleanly rather than guessing (preserve intra-word '&' like R&D)
    if "&&" in text or "||" in text or "|" in text:
        raise MalformedRequirementError(f"Unsupported symbolic operator in requirement: {expr!r}")
    if re.search(r"(?:^|[\s(])!", text) or re.search(r"!(?:$|[\s)])", text):
        raise MalformedRequirementError(f"Unsupported symbolic operator in requirement: {expr!r}")
    if re.search(r"(?<![A-Za-z0-9])&|&(?![A-Za-z0-9])", text):
        raise MalformedRequirementError(f"Unsupported symbolic operator in requirement: {expr!r}")

    raw_tokens: List[Tuple[str, str]] = []
    buf: List[str] = []

    def _flush_buf() -> None:
        nonlocal buf
        chunk = "".join(buf).strip()
        buf = []
        if not chunk:
            return
        for word in re.split(r"\s+", chunk):
            # AND/OR are uppercase-only so natural-language skills like "Research and Development" stay intact
            if word in ("AND", "OR"):
                raw_tokens.append(("OP", word))
            elif word.upper() in UNSUPPORTED_WORD_OPERATORS:
                raise MalformedRequirementError(f"Unsupported operator '{word}' in requirement: {expr!r}")
            else:
                raw_tokens.append(("WORD", word))

    for ch in text:
        if ch == "(":
            _flush_buf()
            raw_tokens.append(("LPAREN", "("))
        elif ch == ")":
            _flush_buf()
            raw_tokens.append(("RPAREN", ")"))
        else:
            buf.append(ch)
    _flush_buf()

    # Coalesce adjacent WORD tokens into multi-word SKILL tokens (e.g. "REST APIs", "Google Cloud")
    merged: List[Tuple[str, str]] = []
    word_run: List[str] = []
    for kind, val in raw_tokens:
        if kind == "WORD":
            word_run.append(val)
        else:
            if word_run:
                merged.append(("SKILL", " ".join(word_run)))
                word_run = []
            merged.append((kind, val))
    if word_run:
        merged.append(("SKILL", " ".join(word_run)))

    if not merged:
        raise MalformedRequirementError("Requirement expression contains no valid skills.")
    return merged


class _RequirementParser:
    """Recursive-descent parser: OR (lowest precedence) < AND (higher precedence) < parentheses/skill."""

    def __init__(self, tokens: List[Tuple[str, str]], original_expr: str, max_depth: int = MAX_NESTING_DEPTH) -> None:
        self.tokens = tokens
        self.pos = 0
        self.depth = 0
        self.max_depth = max_depth
        self.original_expr = original_expr

    def _peek(self) -> Optional[Tuple[str, str]]:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _consume(self) -> Tuple[str, str]:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def parse(self) -> ExprNode:
        node = self._parse_or()
        if self._peek() is not None:
            tok = self._peek()
            raise MalformedRequirementError(
                f"Unexpected token {tok[1]!r} in requirement: {self.original_expr!r}"
            )
        return node

    def _parse_or(self) -> ExprNode:
        node = self._parse_and()
        while self._peek() == ("OP", "OR"):
            self._consume()
            right = self._parse_and()
            node = OrNode(node, right)
        return node

    def _parse_and(self) -> ExprNode:
        node = self._parse_atom()
        while self._peek() == ("OP", "AND"):
            self._consume()
            right = self._parse_atom()
            node = AndNode(node, right)
        return node

    def _parse_atom(self) -> ExprNode:
        tok = self._peek()
        if tok is None:
            raise MalformedRequirementError(
                f"Unexpected end of expression in requirement: {self.original_expr!r}"
            )
        kind, val = tok
        if kind == "LPAREN":
            if self.depth + 1 > self.max_depth:
                raise MalformedRequirementError(
                    f"Excessive parenthesis nesting depth (max {self.max_depth}) in requirement: {self.original_expr!r}"
                )
            self._consume()
            if self._peek() == ("RPAREN", ")"):
                raise MalformedRequirementError(
                    f"Empty parentheses '()' in requirement: {self.original_expr!r}"
                )
            self.depth += 1
            try:
                inner = self._parse_or()
            finally:
                self.depth -= 1
            closing = self._peek()
            if closing != ("RPAREN", ")"):
                raise MalformedRequirementError(
                    f"Missing closing ')' in requirement: {self.original_expr!r}"
                )
            self._consume()
            return inner
        if kind == "SKILL":
            self._consume()
            norm = normalize_skill(val)
            if not norm:
                raise MalformedRequirementError(
                    f"Empty skill in requirement: {self.original_expr!r}"
                )
            return SkillNode(raw=val, normalized=norm)
        raise MalformedRequirementError(
            f"Unexpected token {val!r} in requirement: {self.original_expr!r}"
        )


def parse_requirement(expr: str) -> ExprNode:
    """Parse a requirement string into a validated AST; raises MalformedRequirementError if invalid."""
    tokens = _tokenize_requirement(expr)
    return _RequirementParser(tokens, expr).parse()


def _ast_canonical_signature(root: ExprNode) -> Tuple:
    """Iteratively compute canonical order-invariant AST signature for duplicate requirement prevention."""
    sigs: Dict[int, Tuple] = {}
    stack: List[Tuple[ExprNode, bool]] = [(root, False)]

    while stack:
        node, visited = stack.pop()
        node_id = id(node)
        if isinstance(node, SkillNode):
            sigs[node_id] = ("SKILL", node.normalized)
            continue
        if not visited:
            stack.append((node, True))
            stack.append((node.right, False))
            stack.append((node.left, False))
            continue

        tag = "AND" if isinstance(node, AndNode) else "OR"
        parts: List[Tuple] = []
        for child in (node.left, node.right):
            child_sig = sigs[id(child)]
            if child_sig[0] == tag:
                parts.extend(child_sig[1])
            else:
                parts.append(child_sig)
        unique_parts = tuple(sorted(set(parts)))
        sigs[node_id] = unique_parts[0] if len(unique_parts) == 1 else (tag, unique_parts)

    return sigs[id(root)]


def _evaluate_ast(
    root: ExprNode,
    candidate_display_by_norm: Dict[str, str],
) -> Tuple[bool, List[str], List[str], bool, bool]:
    """Iteratively evaluate AST; return (is_matched, satisfied_items, missing_branches, has_and, has_or)."""
    results: Dict[int, Tuple[bool, List[str], List[str], bool, bool]] = {}
    stack: List[Tuple[ExprNode, bool]] = [(root, False)]

    while stack:
        node, visited = stack.pop()
        node_id = id(node)
        if isinstance(node, SkillNode):
            if node.normalized in candidate_display_by_norm:
                results[node_id] = (True, [candidate_display_by_norm[node.normalized]], [], False, False)
            else:
                results[node_id] = (False, [], [node.raw], False, False)
            continue

        if not visited:
            stack.append((node, True))
            stack.append((node.right, False))
            stack.append((node.left, False))
            continue

        l_ok, l_sat, l_miss, l_and, l_or = results[id(node.left)]
        r_ok, r_sat, r_miss, r_and, r_or = results[id(node.right)]

        if isinstance(node, AndNode):
            matched = l_ok and r_ok
            sat = list(dict.fromkeys(l_sat + r_sat))
            miss = [] if matched else list(dict.fromkeys(l_miss + r_miss))
            results[node_id] = (matched, sat, miss, True, (l_or or r_or))
        else:
            # OrNode: at least one alternative must match
            matched = l_ok or r_ok
            if matched:
                sat = list(dict.fromkeys((l_sat if l_ok else []) + (r_sat if r_ok else [])))
                results[node_id] = (True, sat, [], (l_and or r_and), True)
            else:
                sat = list(dict.fromkeys(l_sat + r_sat))
                results[node_id] = (False, sat, list(dict.fromkeys(l_miss + r_miss)), (l_and or r_and), True)

    return results[id(root)]


def validate_skill_matching(
    required_skills: Iterable[str],
    preferred_skills: Iterable[str],
    candidate_skills: Iterable[str],
) -> Dict[str, object]:
    """Deterministically validate required and preferred logical skill requirements against candidate skills."""
    if required_skills is None or preferred_skills is None or candidate_skills is None:
        raise MalformedRequirementError("required_skills, preferred_skills, and candidate_skills must be iterables.")
    for name, val in (
        ("required_skills", required_skills),
        ("preferred_skills", preferred_skills),
        ("candidate_skills", candidate_skills),
    ):
        if isinstance(val, (str, bytes)):
            raise MalformedRequirementError(f"{name} must be a collection of strings, not a bare {type(val).__name__}.")

    # Map normalized canonical skill -> first seen candidate display text (no duplicate or invented skills)
    candidate_display_by_norm: Dict[str, str] = {}
    for skill in candidate_skills:
        norm = normalize_skill(skill)
        if norm and norm not in candidate_display_by_norm:
            candidate_display_by_norm[norm] = re.sub(r"\s+", " ", skill.strip())

    def classify(skills: Iterable[str], category_name: str):
        matched: List[str] = []
        missing: List[str] = []
        details: List[Dict[str, object]] = []
        seen_signatures: Set[Tuple] = set()

        for raw_req in skills:
            ast = parse_requirement(raw_req)
            sig = _ast_canonical_signature(ast)
            if sig in seen_signatures:
                continue
            seen_signatures.add(sig)

            ok, sat, miss_branches, has_and, has_or = _evaluate_ast(ast, candidate_display_by_norm)
            preserves_raw = raw_req.strip()
            if has_and and has_or:
                expr_type = "MIXED"
            elif has_and:
                expr_type = "AND"
            elif has_or:
                expr_type = "OR"
            else:
                expr_type = "SINGLE"

            if ok:
                matched.append(preserves_raw)
                reason = (
                    f"Matched {expr_type} requirement using candidate skill(s): {', '.join(sat)}."
                )
            else:
                missing.append(preserves_raw)
                if expr_type == "OR":
                    reason = (
                        f"Missing OR requirement: none of [{', '.join(miss_branches)}] found in candidate skills."
                    )
                elif sat:
                    reason = (
                        f"Failed {expr_type} requirement: found [{', '.join(sat)}], missing [{', '.join(miss_branches)}]."
                    )
                else:
                    reason = (
                        f"Missing {expr_type} requirement: [{', '.join(miss_branches)}] not found in candidate skills."
                    )

            details.append(
                {
                    "requirement": preserves_raw,
                    "category": category_name,
                    "status": "matched" if ok else "missing",
                    "expression_type": expr_type,
                    "satisfied_by": sat,
                    "missing_components": miss_branches,
                    "explanation": reason,
                }
            )

        return matched, missing, details

    matched_required, missing_required, req_details = classify(required_skills, "required")
    matched_preferred, missing_preferred, pref_details = classify(preferred_skills, "preferred")

    return {
        "matched_required_skills": matched_required,
        "missing_required_skills": missing_required,
        "matched_preferred_skills": matched_preferred,
        "missing_preferred_skills": missing_preferred,
        "normalized_candidate_skills": sorted(candidate_display_by_norm.keys()),
        "requirement_explanations": {
            "required": req_details,
            "preferred": pref_details,
        },
    }


def _run_prototype_smoke_tests() -> None:
    # Existing prototype Test 1: Case-insensitive matching
    result1 = validate_skill_matching(["Python", "FastAPI"], [], ["python", "FASTAPI"])
    assert result1["matched_required_skills"] == ["Python", "FastAPI"]

    # Existing prototype Test 2: Duplicate candidate skills
    result2 = validate_skill_matching(["Python"], [], ["Python", "python", "PYTHON"])
    assert result2["matched_required_skills"] == ["Python"]

    # Existing prototype Test 3: Skill aliases
    result3 = validate_skill_matching(["PostgreSQL", "REST APIs"], [], ["Postgres", "REST API"])
    assert result3["matched_required_skills"] == ["PostgreSQL", "REST APIs"]

    # Existing prototype Test 4: Required and preferred separation
    result4 = validate_skill_matching(["Python", "AWS"], ["Docker", "Redis"], ["Python", "Docker"])
    assert result4["matched_required_skills"] == ["Python"]
    assert result4["missing_required_skills"] == ["AWS"]
    assert result4["matched_preferred_skills"] == ["Docker"]
    assert result4["missing_preferred_skills"] == ["Redis"]

    # Expected compound example output
    expected_example = validate_skill_matching(
        ["Python", "Django OR FastAPI", "AWS AND Docker"],
        ["Redis", "Kubernetes OR Terraform"],
        ["Python", "FastAPI", "AWS", "Docker", "Terraform"],
    )
    assert expected_example["matched_required_skills"] == ["Python", "Django OR FastAPI", "AWS AND Docker"]
    assert expected_example["missing_required_skills"] == []
    assert expected_example["matched_preferred_skills"] == ["Kubernetes OR Terraform"]
    assert expected_example["missing_preferred_skills"] == ["Redis"]

    print("All 4 original prototype edge-case tests + compound expected example passed!")
    print(json.dumps(expected_example, indent=4))


if __name__ == "__main__":
    _run_prototype_smoke_tests()
