
import logging
import threading

import cv2
import numpy as np
import onnxruntime as ort
from insightface.app import FaceAnalysis


logger = logging.getLogger(__name__)


class FaceEngine:
    def __init__(self):
        self.model_name = "buffalo_l"
        self.detection_size = (640, 640)
        self.detection_threshold = 0.5
        self.providers = self.select_providers(ort.get_available_providers())

        self._app = None
        self._initialization_lock = threading.Lock()
        self._inference_lock = threading.Lock()

    @staticmethod
    def select_providers(available_providers: list[str]) -> list[str]:
        if "CUDAExecutionProvider" in available_providers:
            return ["CUDAExecutionProvider", "CPUExecutionProvider"]
        return ["CPUExecutionProvider"]

    def _create_app(self, providers):
        app = FaceAnalysis(
            name=self.model_name,
            allowed_modules=["detection", "recognition"],
            providers=providers,
        )
        app.prepare(
            ctx_id=0 if "CUDAExecutionProvider" in providers else -1,
            det_size=self.detection_size,
            det_thresh=self.detection_threshold,
        )
        return app

    def initialize(self):
        if self._app is not None:
            return

        with self._initialization_lock:
            if self._app is not None:
                return

            try:
                app = self._create_app(self.providers)
            except Exception as cuda_error:
                if "CUDAExecutionProvider" not in self.providers:
                    raise RuntimeError(
                        f"Failed to initialize face recognition model: {cuda_error}"
                    ) from cuda_error

                logger.warning(
                    "CUDA face model initialization failed; retrying with CPU.",
                    exc_info=True,
                )
                self.providers = ["CPUExecutionProvider"]
                try:
                    app = self._create_app(self.providers)
                except Exception as cpu_error:
                    raise RuntimeError(
                        "Failed to initialize face recognition with CUDA "
                        f"and CPU fallback: {cpu_error}"
                    ) from cpu_error

            self._app = app
            logger.info("Face recognition initialized with %s.", self.providers)

    def analyze(self, frame):
        if not isinstance(frame, np.ndarray):
            raise ValueError("Frame must be a NumPy array.")

        if frame.size == 0:
            raise ValueError("Frame cannot be empty.")

        if frame.dtype != np.uint8:
            raise ValueError("Frame must use uint8 image data.")

        if frame.ndim != 3 or frame.shape[2] != 3:
            raise ValueError("Frame must be a three-channel BGR image.")

        self.initialize()

        with self._inference_lock:
            try:
                return self._app.get(frame)
            except Exception:
                if "CUDAExecutionProvider" not in self.providers:
                    raise

                logger.warning(
                    "CUDA face inference failed; retrying with CPU.",
                    exc_info=True,
                )
                try:
                    cpu_app = self._create_app(["CPUExecutionProvider"])
                    faces = cpu_app.get(frame)
                except Exception as cpu_error:
                    raise RuntimeError(
                        "Face inference failed with CUDA and CPU fallback: "
                        f"{cpu_error}"
                    ) from cpu_error

                self._app = cpu_app
                self.providers = ["CPUExecutionProvider"]
                return faces

    @property
    def is_initialized(self):
        return self._app is not None


face_engine = FaceEngine()
