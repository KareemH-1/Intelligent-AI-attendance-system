import numpy as np

from terminal.router import face_box_payload, get_enrolled_student_embeddings
from vision_layer.embedding_service import embedding_service
from vision_layer.engine import FaceEngine
from terminal.recognition import FaceCapture


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.query = None
        self.parameters = None

    def execute(self, query, *parameters):
        self.query = query
        self.parameters = parameters

    def fetchall(self):
        return self.rows


def test_enrolled_students_without_accounts_are_eligible_for_face_matching():
    rows = [(12, 34, b"embedding", "Student")]
    cursor = FakeCursor(rows)

    result = get_enrolled_student_embeddings(cursor, offering_id=56)

    assert result == rows
    assert (
        "SELECT p.person_id, fe.embedding, p.full_name, s.student_id"
        in cursor.query
    )
    assert "LEFT JOIN UserAccounts ua" in cursor.query
    assert "(ua.account_id IS NULL OR ua.is_active = 1)" in cursor.query
    assert "INNER JOIN UserAccounts" not in cursor.query
    assert cursor.parameters == (
        56,
        embedding_service.model_name,
        embedding_service.expected_dimension,
    )


def test_face_box_payload_includes_source_frame_dimensions():
    face_capture = FaceCapture(
        embedding=np.zeros(512, dtype=np.float32),
        bbox=(32, 48, 192, 208),
        frame_width=640,
        frame_height=480,
    )

    assert face_box_payload(face_capture) == {
        "x": 32,
        "y": 48,
        "width": 160,
        "height": 160,
        "frame_width": 640,
        "frame_height": 480,
    }


def test_face_engine_prefers_cuda_and_keeps_cpu_fallback():
    assert FaceEngine.select_providers(
        ["CUDAExecutionProvider", "CPUExecutionProvider"]
    ) == ["CUDAExecutionProvider", "CPUExecutionProvider"]
    assert FaceEngine.select_providers(
        ["CPUExecutionProvider"]
    ) == ["CPUExecutionProvider"]
