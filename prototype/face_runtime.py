import logging

import onnxruntime as ort
from insightface.app import FaceAnalysis


logger = logging.getLogger(__name__)
CUDA_PROVIDER = "CUDAExecutionProvider"
CPU_PROVIDER = "CPUExecutionProvider"


class FaceAnalysisRunner:
    def __init__(self, det_size, allowed_modules=None):
        self.det_size = det_size
        self.allowed_modules = allowed_modules or ["detection", "recognition"]
        self.providers = self.select_providers(ort.get_available_providers())

        try:
            self.app = self._create_app(self.providers)
        except Exception as cuda_error:
            if CUDA_PROVIDER not in self.providers:
                raise RuntimeError(
                    f"Failed to initialize face recognition: {cuda_error}"
                ) from cuda_error

            logger.warning(
                "CUDA face model initialization failed; retrying with CPU.",
                exc_info=True,
            )
            self.providers = [CPU_PROVIDER]
            try:
                self.app = self._create_app(self.providers)
            except Exception as cpu_error:
                raise RuntimeError(
                    "Failed to initialize face recognition with CUDA "
                    f"and CPU fallback: {cpu_error}"
                ) from cpu_error

        logger.info("Face analysis initialized with %s.", self.providers)

    @staticmethod
    def select_providers(available_providers: list[str]) -> list[str]:
        if CUDA_PROVIDER in available_providers:
            return [CUDA_PROVIDER, CPU_PROVIDER]
        return [CPU_PROVIDER]

    def _create_app(self, providers):
        app = FaceAnalysis(
            name="buffalo_l",
            allowed_modules=self.allowed_modules,
            providers=providers,
        )
        app.prepare(
            ctx_id=0 if CUDA_PROVIDER in providers else -1,
            det_size=self.det_size,
        )
        return app

    def get(self, frame):
        try:
            return self.app.get(frame)
        except Exception:
            if CUDA_PROVIDER not in self.providers:
                raise

            logger.warning(
                "CUDA face inference failed; retrying with CPU.",
                exc_info=True,
            )
            try:
                cpu_app = self._create_app([CPU_PROVIDER])
                faces = cpu_app.get(frame)
            except Exception as cpu_error:
                raise RuntimeError(
                    "Face inference failed with CUDA and CPU fallback: "
                    f"{cpu_error}"
                ) from cpu_error

            self.app = cpu_app
            self.providers = [CPU_PROVIDER]
            return faces


def create_face_analysis(det_size, allowed_modules=None):
    return FaceAnalysisRunner(det_size, allowed_modules)
