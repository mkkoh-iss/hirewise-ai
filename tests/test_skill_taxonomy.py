"""Unit tests for shared.skill_taxonomy.

Covers normalize_skill and skills_match with canonical names, aliases,
mixed case, and edge cases.
"""
from __future__ import annotations

import pytest

from shared.skill_taxonomy import normalize_skill, skills_match, SKILL_SYNONYMS


# ---------------------------------------------------------------------------
# normalize_skill tests
# ---------------------------------------------------------------------------

class TestNormalizeSkill:
    """Tests for the normalize_skill helper."""

    def test_canonical_name_unchanged(self):
        """Canonical names should be returned as-is (lowercase)."""
        assert normalize_skill("python") == "python"
        assert normalize_skill("javascript") == "javascript"
        assert normalize_skill("kubernetes") == "kubernetes"

    def test_canonical_name_case_insensitive(self):
        """Canonical names with mixed case must still resolve."""
        assert normalize_skill("Python") == "python"
        assert normalize_skill("JavaScript") == "javascript"
        assert normalize_skill("TensorFlow") == "tensorflow"

    def test_alias_js_to_javascript(self):
        """'JS' must resolve to 'javascript'."""
        assert normalize_skill("JS") == "javascript"
        assert normalize_skill("js") == "javascript"

    def test_alias_k8s_to_kubernetes(self):
        """'k8s' must resolve to 'kubernetes'."""
        assert normalize_skill("k8s") == "kubernetes"
        assert normalize_skill("K8S") == "kubernetes"

    def test_alias_ml_to_machine_learning(self):
        """'ml' must resolve to 'machine learning'."""
        assert normalize_skill("ml") == "machine learning"
        assert normalize_skill("ML") == "machine learning"

    def test_alias_sklearn_to_scikit_learn(self):
        """'sklearn' must resolve to 'scikit-learn'."""
        assert normalize_skill("sklearn") == "scikit-learn"

    def test_alias_ts_to_typescript(self):
        """'ts' must resolve to 'typescript'."""
        assert normalize_skill("ts") == "typescript"

    def test_alias_aws_not_overridden(self):
        """'aws' must resolve to 'amazon web services'."""
        assert normalize_skill("aws") == "amazon web services"

    def test_unknown_skill_returned_lowercase(self):
        """Unknown skills should be returned lowercase and stripped."""
        assert normalize_skill("Rust") == "rust"
        assert normalize_skill("  Haskell  ") == "haskell"

    def test_nlp_alias(self):
        """'nlp' must resolve to 'natural language processing'."""
        assert normalize_skill("nlp") == "natural language processing"
        assert normalize_skill("NLP") == "natural language processing"

    def test_all_canonical_names_return_themselves(self):
        """Every canonical key in SKILL_SYNONYMS must normalise to itself."""
        for canonical in SKILL_SYNONYMS:
            assert normalize_skill(canonical) == canonical, (
                f"Canonical '{canonical}' did not normalise to itself"
            )

    def test_all_aliases_resolve_to_canonical(self):
        """Every alias in SKILL_SYNONYMS must normalise to its canonical form."""
        for canonical, aliases in SKILL_SYNONYMS.items():
            for alias in aliases:
                result = normalize_skill(alias)
                assert result == canonical, (
                    f"Alias '{alias}' resolved to '{result}', expected '{canonical}'"
                )


# ---------------------------------------------------------------------------
# skills_match tests
# ---------------------------------------------------------------------------

class TestSkillsMatch:
    """Tests for the skills_match helper."""

    def test_same_canonical_matches(self):
        """Two canonical names that are equal must match."""
        assert skills_match("python", "python") is True

    def test_case_insensitive_match(self):
        """Matching must be case-insensitive."""
        assert skills_match("Python", "python") is True
        assert skills_match("JAVA", "java") is True

    def test_alias_to_canonical_matches(self):
        """An alias on either side must match the canonical."""
        assert skills_match("JS", "JavaScript") is True
        assert skills_match("JavaScript", "JS") is True
        assert skills_match("k8s", "Kubernetes") is True
        assert skills_match("sklearn", "Scikit-learn") is True

    def test_two_aliases_same_canonical_match(self):
        """Two different aliases of the same canonical must match."""
        assert skills_match("ml", "machine-learning") is True

    def test_different_skills_do_not_match(self):
        """Genuinely different skills must not match."""
        assert skills_match("Python", "Java") is False
        assert skills_match("Docker", "Kubernetes") is False
        assert skills_match("React", "Vue") is False

    def test_unknown_skill_exact_match(self):
        """Unknown skills must still match when identical."""
        assert skills_match("Rust", "Rust") is True
        assert skills_match("rust", "Rust") is True

    def test_unknown_skill_no_false_positive(self):
        """Different unknown skills must not match."""
        assert skills_match("Rust", "Haskell") is False
