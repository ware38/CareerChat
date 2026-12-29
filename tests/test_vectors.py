"""실제 API 호출 없이 공고 임베딩과 학습 자료 검색의 공통 동작을 검증한다."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent import materials
from rag import vectors


def response(*rows):
    return SimpleNamespace(data=[SimpleNamespace(index=index, embedding=value) for index, value in rows])


class VectorTests(unittest.TestCase):
    def test_job_vectors_are_sorted_and_must_have_1536_dimensions(self):
        api = Mock()
        first, second = [1.0] * 1536, [2.0] * 1536
        api.embeddings.create.return_value = response((1, second), (0, first))
        self.assertEqual(vectors.embed(["a", "b"], "demo", api), [first, second])
        api.embeddings.create.assert_called_once_with(model="demo", input=["a", "b"], dimensions=1536)
        api.embeddings.create.return_value = response((0, [1.0, 0.0]))
        with self.assertRaises(ValueError):
            vectors.embed(["a"], "demo", api)

    def test_materials_use_same_model_resolution_and_restore_response_order(self):
        api = Mock()
        api.embeddings.create.return_value = response((1, [0.0, 1.0]), (0, [1.0, 0.0]))
        with patch.dict(os.environ, {"EMBEDDING_MODEL": ""}), patch(
                "rag.models.dotenv_values", return_value={"EMBEDDING_MODEL": "local-model"}):
            self.assertEqual(materials.embed(api, ["a", "b"]), [[1.0, 0.0], [0.0, 1.0]])
            api.embeddings.create.assert_called_once_with(model="local-model", input=["a", "b"])

    def test_materials_reject_missing_duplicate_or_inconsistent_vectors(self):
        api = Mock()
        for rows in [((0, [1]),), ((0, [1]), (0, [2])), ((0, [1]), (1, [1, 2])),
                     ((0, [1]), (1, [0])), ((0, [1]), (1, [float("nan")]))]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                api.embeddings.create.return_value = response(*rows)
                materials.embed(api, ["a", "b"])

    def test_incompatible_material_vectors_fall_back_to_topics(self):
        api = Mock()
        api.embeddings.create.return_value = response((0, [1.0, 0.0]))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "cache.json"
            data = dict(fingerprint=materials._fingerprint(), vectors=[[1.0]] * len(materials.MATERIALS))
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(materials.search(["SQL"], api, path=path), materials.search(["SQL"]))
            path.write_text("{", encoding="utf-8")
            self.assertEqual(materials.search(["SQL"], api, path=path), materials.search(["SQL"]))
            api.embeddings.create.assert_called_once()
