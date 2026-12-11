from dataclasses import dataclass

import cv2
import numpy as np
from fastapi import HTTPException

from vision_layer.embedding_service import embedding_service
from vision_layer.face_detector import face_detector
from vision_layer.quality_validator import quality_validator
from vision_layer.verification import face_verification


MAX_IMAGE_SIZE = 8 * 1024 * 1024


@dataclass(frozen=True)
class FaceCapture:
    embedding: np.ndarray
    bbox: tuple[int, int, int, int]
    frame_width: int
    frame_height: int


def extract_face_capture(image_bytes: bytes) -> FaceCapture:
    if not image_bytes:
        raise HTTPException(status_code=400, detail="The camera frame is empty.")
    if len(image_bytes) > MAX_IMAGE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="The camera frame exceeds the 8 MB size limit.",
        )

    image = cv2.imdecode(
        np.frombuffer(image_bytes, dtype=np.uint8),
        cv2.IMREAD_COLOR,
    )
    if image is None:
        raise HTTPException(
            status_code=400,
            detail="The camera frame could not be decoded.",
        )

    detection = face_detector.detect(image)
    if not detection.is_valid:
        raise HTTPException(status_code=422, detail=detection.message)

    quality = quality_validator.validate(detection, image)
    if not quality.is_valid:
        raise HTTPException(status_code=422, detail=quality.message)

    result = embedding_service.generate(detection)
    if not result.is_valid or result.embedding is None:
        raise HTTPException(status_code=422, detail=result.message)

    if detection.bbox is None:
        raise HTTPException(
            status_code=422,
            detail="The detected face boundary is unavailable.",
        )

    return FaceCapture(
        embedding=result.embedding,
        bbox=tuple(int(value) for value in detection.bbox),
        frame_width=image.shape[1],
        frame_height=image.shape[0],
    )


def extract_embedding(image_bytes: bytes) -> np.ndarray:
    return extract_face_capture(image_bytes).embedding


def identify_person(embedding: np.ndarray, embedding_rows) -> dict:
    if not embedding_rows:
        raise HTTPException(
            status_code=409,
            detail="No active face registration is available for this person.",
        )

    scores = {}
    try:
        for row in embedding_rows:
            person_id = int(row[0])
            stored_embedding = embedding_service.deserialize(row[1])
            similarity = face_verification.calculate_similarity(
                embedding,
                stored_embedding,
            )
            scores[person_id] = max(scores.get(person_id, -1.0), similarity)
    except (TypeError, ValueError) as error:
        raise HTTPException(
            status_code=503,
            detail="A stored face registration is invalid.",
        ) from error

    matching_people = [
        (person_id, score)
        for person_id, score in scores.items()
        if score >= face_verification.similarity_threshold
    ]
    if not matching_people:
        raise HTTPException(
            status_code=409,
            detail="Face identity could not be verified. Please try again.",
        )
    if len(matching_people) > 1:
        raise HTTPException(
            status_code=409,
            detail="The face match is ambiguous. Please try again.",
        )

    person_id, similarity = matching_people[0]
    return {
        "person_id": person_id,
        "similarity": similarity,
    }
