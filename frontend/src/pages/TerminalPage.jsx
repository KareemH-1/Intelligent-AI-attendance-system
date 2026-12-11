import { useCallback, useEffect, useRef, useState } from "react";
import { Navigate } from "react-router";
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  Clock3,
  LogOut,
  RefreshCw,
  VideoOff,
} from "lucide-react";

import terminalApi, { TERMINAL_TOKEN_KEY } from "../services/terminalApi";
import "./TerminalPage.css";

function getErrorMessage(error, fallback) {
  const detail = error?.response?.data?.detail;
  return typeof detail === "string" ? detail : fallback;
}

function getCameraMessage(error) {
  if (!window.isSecureContext) {
    return "Camera access requires HTTPS or localhost. Open this page using a secure connection.";
  }

  switch (error?.name) {
    case "NotAllowedError":
    case "SecurityError":
      return "Camera permission is blocked. Allow camera access in your browser settings, then retry.";
    case "NotFoundError":
      return "No camera was found. Connect a camera and retry.";
    case "NotReadableError":
      return "The camera may be in use by another app. Close that app and retry.";
    default:
      return error?.message || "The camera could not be started. Check its connection and retry.";
  }
}

function formatCountdown(milliseconds) {
  const totalSeconds = Math.max(0, Math.ceil(milliseconds / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

function getAttendanceTiming(session, now) {
  const cutoff = new Date(session.late_cutoff);
  if (Number.isNaN(cutoff.getTime())) return null;

  const remainingMilliseconds = cutoff.getTime() - now.getTime();
  return {
    isLate: remainingMilliseconds < 0,
    remainingMilliseconds: Math.max(0, remainingMilliseconds),
  };
}

export default function TerminalPage() {
  const videoRef = useRef(null);
  const canvasRef = useRef(null);
  const streamRef = useRef(null);
  const cameraAttemptRef = useRef(0);
  const recognitionInFlightRef = useRef(false);

  const [terminal, setTerminal] = useState(null);
  const [clockOffsetMs, setClockOffsetMs] = useState(0);
  const [clockNow, setClockNow] = useState(() => new Date());
  const [restoring, setRestoring] = useState(
    () => Boolean(sessionStorage.getItem(TERMINAL_TOKEN_KEY)),
  );
  const [pageLoading, setPageLoading] = useState(false);
  const [schedule, setSchedule] = useState([]);
  const [activeSession, setActiveSession] = useState(null);
  const [cameraReady, setCameraReady] = useState(false);
  const [cameraStarting, setCameraStarting] = useState(false);
  const [cameraError, setCameraError] = useState("");
  const [scanMessage, setScanMessage] = useState("");
  const [faceCandidate, setFaceCandidate] = useState(null);
  const [scanPaused, setScanPaused] = useState(false);
  const [manualInstructorFormOpen, setManualInstructorFormOpen] = useState(false);
  const [manualInstructorId, setManualInstructorId] = useState("");
  const [manualInstructorPassword, setManualInstructorPassword] = useState("");
  const [detecting, setDetecting] = useState(false);
  const [actionLoading, setActionLoading] = useState(false);
  const [endConfirmation, setEndConfirmation] = useState(false);
  const [feedback, setFeedback] = useState(null);

  const syncClock = useCallback((serverNow) => {
    if (typeof serverNow !== "string") return;
    const parsedServerTime = new Date(serverNow);
    if (!Number.isNaN(parsedServerTime.getTime())) {
      setClockOffsetMs(parsedServerTime.getTime() - Date.now());
    }
  }, []);

  useEffect(() => {
    const updateClock = () => {
      setClockNow(new Date(Date.now() + clockOffsetMs));
    };
    updateClock();
    const intervalId = setInterval(updateClock, 1000);
    return () => clearInterval(intervalId);
  }, [clockOffsetMs]);

  useEffect(() => {
    if (!feedback) return undefined;
    const timeoutId = setTimeout(() => setFeedback(null), 8000);
    return () => clearTimeout(timeoutId);
  }, [feedback]);

  useEffect(() => {
    const previewUrl = faceCandidate?.previewUrl;
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    };
  }, [faceCandidate]);

  const stopCamera = useCallback(() => {
    cameraAttemptRef.current += 1;
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
    setCameraReady(false);
    setCameraStarting(false);
  }, []);

  const startCamera = useCallback(async () => {
    stopCamera();
    const attempt = ++cameraAttemptRef.current;
    setCameraError("");
    setCameraStarting(true);

    let stream;
    try {
      if (!window.isSecureContext) {
        throw new Error(
          "Camera access requires HTTPS or localhost. Open this page using a secure connection.",
        );
      }
      if (!navigator.mediaDevices?.getUserMedia) {
        throw new Error("This browser does not support camera access.");
      }

      stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {
          facingMode: { ideal: "user" },
          width: { ideal: 1280 },
          height: { ideal: 720 },
        },
      });

      if (cameraAttemptRef.current !== attempt) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }

      const video = videoRef.current;
      const videoTrack = stream.getVideoTracks()[0];
      if (!video || !videoTrack) {
        throw new Error("The camera preview could not be initialized.");
      }

      streamRef.current = stream;
      video.srcObject = stream;
      videoTrack.addEventListener(
        "ended",
        () => {
          if (cameraAttemptRef.current !== attempt) return;
          streamRef.current = null;
          if (video.srcObject === stream) video.srcObject = null;
          setCameraReady(false);
          setCameraError("The camera disconnected. Check it and retry.");
        },
        { once: true },
      );

      await video.play();
      await new Promise((resolve, reject) => {
        if (video.readyState >= 2 && video.videoWidth > 0) {
          resolve();
          return;
        }

        const cleanup = () => {
          clearTimeout(timeoutId);
          video.removeEventListener("loadeddata", handleLoadedData);
          video.removeEventListener("error", handleError);
        };
        const handleLoadedData = () => {
          if (video.videoWidth > 0 && video.videoHeight > 0) {
            cleanup();
            resolve();
          }
        };
        const handleError = () => {
          cleanup();
          reject(new Error("The camera preview could not be loaded."));
        };
        const timeoutId = setTimeout(() => {
          cleanup();
          reject(new Error("The camera preview did not start in time."));
        }, 10000);
        video.addEventListener("loadeddata", handleLoadedData);
        video.addEventListener("error", handleError);
      });

      if (cameraAttemptRef.current === attempt) {
        setCameraReady(true);
      } else {
        stream.getTracks().forEach((track) => track.stop());
      }
    } catch (error) {
      if (cameraAttemptRef.current === attempt) {
        stream?.getTracks().forEach((track) => track.stop());
        if (streamRef.current === stream) streamRef.current = null;
        if (videoRef.current?.srcObject === stream) {
          videoRef.current.srcObject = null;
        }
        setCameraError(getCameraMessage(error));
      }
    } finally {
      if (cameraAttemptRef.current === attempt) {
        setCameraStarting(false);
      }
    }
  }, [stopCamera]);

  const openAttendanceSession = useCallback(async (slotId) => {
    const response = await terminalApi.post(
      `/terminal/sessions/${slotId}/open`,
    );
    syncClock(response.data.session?.local_now);
    setActiveSession(response.data.session);
    return response.data.session;
  }, [syncClock]);

  const loadTerminalView = useCallback(async () => {
    setPageLoading(true);
    setFeedback(null);
    try {
      const activeResponse = await terminalApi.get("/terminal/sessions/active");
      syncClock(activeResponse.data.local_now);
      if (activeResponse.data.session) {
        setActiveSession(activeResponse.data.session);
        setSchedule([]);
      } else {
        setActiveSession(null);
        setFaceCandidate(null);
        setScanMessage("");
        const scheduleResponse = await terminalApi.get(
          "/terminal/schedule/today",
        );
        syncClock(scheduleResponse.data.local_now);
        const items = scheduleResponse.data.items || [];
        setSchedule(items);
        const currentSlot = items.find(
          (slot) =>
            slot.is_current &&
            (slot.session_status === null || slot.session_status === "Scheduled"),
        );
        if (currentSlot) {
          await openAttendanceSession(currentSlot.slot_id);
        }
      }
    } catch (error) {
      setFeedback({
        type: "error",
        title: "Schedule unavailable",
        message: getErrorMessage(error, "Could not load today’s hall schedule."),
      });
    } finally {
      setPageLoading(false);
    }
  }, [openAttendanceSession, syncClock]);

  useEffect(() => {
    let cancelled = false;
    const token = sessionStorage.getItem(TERMINAL_TOKEN_KEY);
    if (!token) {
      setRestoring(false);
      return () => {
        cancelled = true;
      };
    }

    terminalApi
      .get("/terminal/me")
      .then((response) => {
        if (!cancelled) setTerminal(response.data);
      })
      .catch(() => {
        if (!cancelled) {
          sessionStorage.removeItem(TERMINAL_TOKEN_KEY);
          setTerminal(null);
        }
      })
      .finally(() => {
        if (!cancelled) setRestoring(false);
      });

    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (terminal) loadTerminalView();
  }, [terminal, loadTerminalView]);

  const activeSessionId = activeSession?.session_id;
  const previousSessionIdRef = useRef(null);
  useEffect(() => {
    if (previousSessionIdRef.current === activeSessionId) return;
    previousSessionIdRef.current = activeSessionId ?? null;
    setFaceCandidate(null);
    setScanPaused(false);
    setManualInstructorFormOpen(false);
    setManualInstructorId("");
    setManualInstructorPassword("");
    setScanMessage("");
    setEndConfirmation(false);
  }, [activeSessionId]);

  useEffect(() => {
    if (!terminal || !activeSessionId) return undefined;

    let cancelled = false;
    const refreshActiveSession = async () => {
      try {
        const response = await terminalApi.get("/terminal/sessions/active");
        if (cancelled) return;
        syncClock(response.data.local_now);

        if (!response.data.session) {
          stopCamera();
          setActiveSession(null);
          setFaceCandidate(null);
          setScanMessage("");
          await loadTerminalView();
        } else {
          setActiveSession(response.data.session);
        }
      } catch (error) {
        if (!cancelled) {
          setFeedback({
            type: "error",
            title: "Could not refresh lecture",
            message: getErrorMessage(error, "Could not refresh the active lecture."),
          });
        }
      }
    };

    const intervalId = setInterval(refreshActiveSession, 30000);
    return () => {
      cancelled = true;
      clearInterval(intervalId);
    };
  }, [activeSessionId, loadTerminalView, stopCamera, syncClock, terminal]);

  useEffect(() => {
    if (!terminal || activeSessionId) return undefined;

    let cancelled = false;
    const refreshSchedule = async () => {
      try {
        const activeResponse = await terminalApi.get("/terminal/sessions/active");
        if (cancelled) return;
        syncClock(activeResponse.data.local_now);
        if (activeResponse.data.session) {
          setActiveSession(activeResponse.data.session);
          setSchedule([]);
          return;
        }

        const response = await terminalApi.get("/terminal/schedule/today");
        if (!cancelled) {
          syncClock(response.data.local_now);
          const items = response.data.items || [];
          setSchedule(items);
          const currentSlot = items.find(
            (slot) =>
              slot.is_current &&
              (slot.session_status === null || slot.session_status === "Scheduled"),
          );
          if (currentSlot) {
            await openAttendanceSession(currentSlot.slot_id);
          }
        }
      } catch (error) {
        if (!cancelled) {
          setFeedback({
            type: "error",
            title: "Schedule refresh failed",
            message: getErrorMessage(error, "Could not refresh today’s schedule."),
          });
        }
      }
    };

    const intervalId = setInterval(refreshSchedule, 60000);
    return () => {
      cancelled = true;
      clearInterval(intervalId);
    };
  }, [activeSessionId, openAttendanceSession, syncClock, terminal]);

  useEffect(() => {
    const stream = streamRef.current;
    const video = videoRef.current;
    if (!cameraReady || !stream || !video || video.srcObject === stream) return;

    video.srcObject = stream;
    video.play().catch(() => {
      if (streamRef.current === stream) {
        setCameraReady(false);
        setCameraError("The camera preview stopped. Try enabling the camera again.");
      }
    });
  }, [activeSession, cameraReady]);

  const autoCameraSessionRef = useRef(null);
  useEffect(() => {
    if (
      !terminal ||
      !activeSessionId ||
      autoCameraSessionRef.current === activeSessionId
    ) {
      return;
    }

    autoCameraSessionRef.current = activeSessionId;
    startCamera();
  }, [activeSessionId, startCamera, terminal]);

  useEffect(() => {
    const handleUnauthorized = () => {
      stopCamera();
      setTerminal(null);
      setActiveSession(null);
      setFaceCandidate(null);
      setScanMessage("");
      setFeedback({
        type: "error",
        title: "Terminal sign-in required",
        message: "Terminal access expired or was deactivated. Sign in again.",
      });
    };

    window.addEventListener("terminal:unauthorized", handleUnauthorized);
    return () => {
      window.removeEventListener("terminal:unauthorized", handleUnauthorized);
    };
  }, [stopCamera]);

  useEffect(
    () => () => {
      cameraAttemptRef.current += 1;
      if (streamRef.current) {
        streamRef.current.getTracks().forEach((track) => track.stop());
        streamRef.current = null;
      }
    },
    [],
  );

  const handleLogout = () => {
    cameraAttemptRef.current += 1;
    stopCamera();
    sessionStorage.removeItem(TERMINAL_TOKEN_KEY);
    setTerminal(null);
    setActiveSession(null);
    setFaceCandidate(null);
    setScanMessage("");
    setSchedule([]);
    setEndConfirmation(false);
    setFeedback(null);
  };

  const captureFrame = useCallback(
    () =>
      new Promise((resolve, reject) => {
        const video = videoRef.current;
        const canvas = canvasRef.current;
        if (!video || !canvas || video.readyState < 2 || !video.videoWidth) {
          reject(new Error("The camera is not ready. Retry camera setup."));
          return;
        }

        const context = canvas.getContext("2d");
        if (!context) {
          reject(new Error("Camera frame processing is unavailable."));
          return;
        }

        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;
        context.drawImage(video, 0, 0, canvas.width, canvas.height);
        canvas.toBlob(
          (blob) => {
            if (blob) resolve(blob);
            else reject(new Error("Could not capture a camera frame."));
          },
          "image/jpeg",
          0.85,
        );
      }),
    [],
  );

  const recognizeSessionFace = useCallback(async () => {
    if (!activeSessionId || !cameraReady) {
      throw new Error("The camera is not ready. Check the camera and try again.");
    }
    if (recognitionInFlightRef.current) return null;

    recognitionInFlightRef.current = true;
    try {
      const blob = await captureFrame();
      const formData = new FormData();
      formData.append("file", blob, "attendance-frame.jpg");
      const response = await terminalApi.post(
        `/terminal/sessions/${activeSessionId}/recognize`,
        formData,
        { headers: { "Content-Type": undefined } },
      );
      return response.data.candidate
        ? { candidate: response.data.candidate, frame: blob }
        : null;
    } finally {
      recognitionInFlightRef.current = false;
    }
  }, [activeSessionId, cameraReady, captureFrame]);

  const showFaceCandidate = useCallback((recognition) => {
    if (!recognition?.candidate) return;
    setFaceCandidate({
      ...recognition.candidate,
      previewUrl: URL.createObjectURL(recognition.frame),
    });
    setScanPaused(true);
  }, []);

  useEffect(() => {
    if (
      !terminal
      || !activeSessionId
      || !cameraReady
      || faceCandidate
      || scanPaused
    ) {
      return undefined;
    }

    let cancelled = false;
    let timeoutId;
    let previousIdentity = null;
    let stableFrames = 0;
    let missedFrames = 0;

    const scan = async () => {
      try {
        const recognition = await recognizeSessionFace();
        if (cancelled) return;
        const candidate = recognition?.candidate;

        if (candidate) {
          const identity = `${candidate.kind}:${candidate.person_id}`;
          stableFrames = identity === previousIdentity ? stableFrames + 1 : 1;
          previousIdentity = identity;
          missedFrames = 0;
          setScanMessage("");
          if (stableFrames >= 3) {
            setFeedback(null);
            showFaceCandidate(recognition);
            return;
          }
        } else {
          previousIdentity = null;
          stableFrames = 0;
        }
      } catch (error) {
        if (cancelled) return;
        previousIdentity = null;
        stableFrames = 0;
        missedFrames += 1;
        if (missedFrames >= 3) {
          setScanMessage(
            getErrorMessage(
              error,
              "Face not recognized yet. Move closer and face the camera. Ask staff for manual attendance if this continues.",
            ),
          );
        }
      }

      if (!cancelled) timeoutId = setTimeout(scan, 1100);
    };

    scan();
    return () => {
      cancelled = true;
      clearTimeout(timeoutId);
    };
  }, [
    activeSessionId,
    cameraReady,
    faceCandidate,
    recognizeSessionFace,
    scanPaused,
    showFaceCandidate,
    terminal,
  ]);

  const handleDetectFace = async () => {
    if (!cameraReady || detecting || actionLoading) return;
    setDetecting(true);
    setFeedback(null);
    setScanMessage("");
    setScanPaused(false);
    try {
      const recognition = await recognizeSessionFace();
      if (recognition) {
        setFeedback(null);
        showFaceCandidate(recognition);
      } else {
        setScanMessage(
          "No match yet. Face the camera and hold still for a moment.",
        );
      }
    } catch (error) {
      setScanMessage(
        getErrorMessage(
          error,
          "We could not verify a face. Move closer and face the camera; ask staff for manual attendance if this continues.",
        ),
      );
    } finally {
      setDetecting(false);
    }
  };

  const handleRejectCandidate = () => {
    setFeedback(null);
    setFaceCandidate(null);
    setScanPaused(true);
    setScanMessage(
      "No problem. Face the camera and try again. If it still does not recognize you, ask staff for manual attendance.",
    );
  };

  const handleConfirmCandidate = async () => {
    if (!faceCandidate || !activeSession || !cameraReady || actionLoading) return;
    setActionLoading(true);
    setFeedback(null);
    try {
      const blob = await captureFrame();
      const formData = new FormData();
      formData.append(
        "file",
        blob,
        faceCandidate.kind === "instructor"
          ? "instructor-frame.jpg"
          : "student-frame.jpg",
      );

      if (faceCandidate.kind === "instructor") {
        const response = await terminalApi.post(
          `/terminal/sessions/${activeSession.slot_id}/start`,
          formData,
          { headers: { "Content-Type": undefined } },
        );
        syncClock(response.data.session?.local_now);
        setActiveSession(response.data.session);
        const registeredAt = response.data.session.actual_start
          ? response.data.session.actual_start.slice(11, 16)
          : "now";
        setFeedback({
          type: "success",
          title: "Instructor verified",
          message: `${response.data.session.instructor_type} registered attendance at ${registeredAt}. The lecture has started.`,
        });
      } else {
        formData.append("expected_person_id", String(faceCandidate.person_id));
        const response = await terminalApi.post(
          `/terminal/sessions/${activeSession.session_id}/attendance`,
          formData,
          { headers: { "Content-Type": undefined } },
        );
        setActiveSession((session) =>
          session
            ? {
                ...session,
                attendance_count: response.data.attendance_count,
              }
            : session,
        );
        setFeedback({
          type: "success",
          title: "Attendance recorded",
          message: `${response.data.student_name}: ${response.data.message}`,
        });
      }
      setScanMessage("");
    } catch (error) {
      setFeedback({
        type: "error",
        title: "Check-in was not recorded",
        message: getErrorMessage(
          error,
          "Face verification did not match. Retry or ask staff for manual attendance.",
        ),
      });
    } finally {
      setActionLoading(false);
      setFaceCandidate(null);
      setScanPaused(true);
    }
  };

  const handleManualInstructorCheckIn = async (event) => {
    event.preventDefault();
    if (
      !activeSession
      || activeSession.session_status !== "Scheduled"
      || actionLoading
    ) {
      return;
    }

    const formData = new FormData();
    formData.append("lecturer_id", manualInstructorId.trim());
    formData.append("password", manualInstructorPassword);

    setActionLoading(true);
    setFeedback(null);
    try {
      const response = await terminalApi.post(
        `/terminal/sessions/${activeSession.slot_id}/start`,
        formData,
        { headers: { "Content-Type": undefined } },
      );
      syncClock(response.data.session?.local_now);
      setActiveSession(response.data.session);
      setManualInstructorFormOpen(false);
      setManualInstructorId("");
      setManualInstructorPassword("");
      setScanPaused(false);
      setFeedback({
        type: "success",
        title: "Lecturer verified",
        message: `${response.data.session.instructor_type} registered attendance. The lecture has started.`,
      });
    } catch (error) {
      setFeedback({
        type: "error",
        title: "Manual lecturer check-in failed",
        message: getErrorMessage(
          error,
          "Could not verify the lecturer ID and password.",
        ),
      });
    } finally {
      setActionLoading(false);
    }
  };

  const handleOpenAttendance = async (slot) => {
    setPageLoading(true);
    setFeedback(null);
    try {
      await openAttendanceSession(slot.slot_id);
    } catch (error) {
      setFeedback({
        type: "error",
        title: "Attendance did not open",
        message: getErrorMessage(error, "Could not open attendance for this lecture."),
      });
    } finally {
      setPageLoading(false);
    }
  };

  const handleEndSession = async () => {
    if (!activeSession || actionLoading) return;
    setActionLoading(true);
    setFeedback(null);
    try {
      const response = await terminalApi.post(
        `/terminal/sessions/${activeSession.session_id}/end`,
      );
      stopCamera();
      setActiveSession(null);
      setFaceCandidate(null);
      setScanMessage("");
      setEndConfirmation(false);
      await loadTerminalView();
      setFeedback({
        type: "success",
        title: "Lecture ended",
        message: response.data.message,
      });
    } catch (error) {
      setFeedback({
        type: "error",
        title: "Could not end lecture",
        message: getErrorMessage(error, "Could not end the lecture session."),
      });
    } finally {
      setActionLoading(false);
    }
  };

  const cameraVisible = Boolean(activeSession);
  const waitingForInstructor = activeSession?.session_status === "Scheduled";
  const attendanceTiming = activeSession
    ? getAttendanceTiming(activeSession, clockNow)
    : null;

  if (!restoring && !terminal) {
    return <Navigate to="/login?tab=terminal" replace />;
  }

  return (
    <div className="terminal-page">
      <header className="terminal-page__header">
        <div className="terminal-brand">
          <div>
            <strong>Attendance System</strong>
            <span>Hall terminal</span>
          </div>
        </div>
        {terminal && (
          <div className="terminal-header__right">
            <div className="terminal-location">
              <span>{terminal.hall_name || `Hall ${terminal.hall_id}`}</span>
              <small>Terminal {terminal.terminal_code}</small>
              <time className="terminal-page__clock" dateTime={clockNow.toISOString()}>
                {clockNow.toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                  second: "2-digit",
                })}
              </time>
            </div>
            <button type="button" className="terminal-logout" onClick={handleLogout}>
              <LogOut size={17} />
              Sign out
            </button>
          </div>
        )}
      </header>

      <main className="terminal-page__main">
        {restoring ? (
          <div className="terminal-loading"><span className="terminal-spinner" />Restoring terminal session…</div>
        ) : pageLoading ? (
          <div className="terminal-loading"><span className="terminal-spinner" />Loading today’s schedule…</div>
        ) : (
          <>
            {feedback && (
              <div
                className={`terminal-alert terminal-alert--${feedback.type}`}
                role={feedback.type === "error" ? "alert" : "status"}
              >
                {feedback.type === "success" ? <CheckCircle2 size={20} /> : <AlertTriangle size={20} />}
                <div className="terminal-alert__content">
                  <strong>{feedback.title || (feedback.type === "success" ? "Done" : "Please try again")}</strong>
                  <span>{feedback.message}</span>
                </div>
              </div>
            )}

            {activeSession ? (
              <section className="terminal-active">
                <div className="terminal-active__heading">
                  <div>
                    <span className="terminal-eyebrow">
                      {waitingForInstructor ? "ATTENDANCE OPEN" : "LECTURE IN PROGRESS"}
                    </span>
                    <h1>{activeSession.course_code} <span>{activeSession.course_name}</span></h1>
                    <p>{activeSession.instructor_name} · {activeSession.instructor_type} · {activeSession.scheduled_start}–{activeSession.scheduled_end}{activeSession.actual_start ? ` · Started ${activeSession.actual_start.slice(11, 16)}` : ""}</p>
                  </div>
                  <p className="terminal-session-state">
                    {waitingForInstructor
                      ? "Early check-in is open."
                      : "Attendance is open."}
                  </p>
                </div>
                {cameraVisible && (
                  <div className="terminal-workspace">
                    <section className="terminal-camera-card">
                      <div className="terminal-camera">
                        <video ref={videoRef} autoPlay muted playsInline />
                        {!cameraReady && (
                          <div className="terminal-camera__overlay">
                            {cameraStarting ? <span className="terminal-spinner" /> : <VideoOff size={32} />}
                            <strong>{cameraStarting ? "Starting camera" : "Camera is off"}</strong>
                            {!cameraStarting && (
                              <span>Allow camera access to enable face check-in.</span>
                            )}
                          </div>
                        )}
                        <div className="terminal-camera-hud">
                          <div>
                            <strong>{terminal?.hall_name || "Hall terminal"}</strong>
                            <span>{activeSession.course_code} · {activeSession.section_code}</span>
                          </div>
                          <div className="terminal-camera-hud__right">
                            <span>
                              {activeSession.actual_start
                                ? `${activeSession.instructor_type} registered at ${activeSession.actual_start.slice(11, 16)}`
                                : "Waiting for instructor"}
                            </span>
                            <strong>{activeSession.attendance_count ?? 0} <small>students present</small></strong>
                          </div>
                        </div>
                        {(cameraError || scanMessage) && (
                          <div className="terminal-camera-feedback" role="alert">
                            <AlertTriangle size={18} />
                            <div>
                              <strong>{cameraError ? "Camera issue" : "Face not confirmed"}</strong>
                              <span>{cameraError || scanMessage}</span>
                            </div>
                          </div>
                        )}
                      </div>
                      <canvas ref={canvasRef} hidden />
                      {!cameraReady ? (
                        <button
                          type="button"
                          className="terminal-button terminal-button--secondary"
                          onClick={startCamera}
                          disabled={cameraStarting}
                        >
                          <Camera size={19} />
                          {cameraStarting ? "Starting camera…" : "Retry camera"}
                        </button>
                      ) : (
                        <div className="terminal-camera-ready">
                          <span />
                          {manualInstructorFormOpen
                            ? "Manual lecturer check-in"
                            : faceCandidate
                              ? "Face match ready to confirm"
                              : scanPaused
                                ? "Ready to scan again"
                                : "Automatic face detection is on"}
                          <span>
                            {manualInstructorFormOpen
                              ? "Enter the assigned lecturer credentials."
                              : faceCandidate
                                ? "Review the captured face and confirm below."
                                : scanPaused
                                  ? "Tap Detect face when the next person is ready."
                                  : "Hold still and look toward the camera."}
                          </span>
                        </div>
                      )}
                    </section>
                    {faceCandidate ? (
                      <aside
                        className="terminal-confirmation"
                        role="dialog"
                        aria-labelledby="terminal-confirmation-title"
                      >
                        <span className="terminal-guidance__eyebrow">FACE MATCH FOUND</span>
                        <div className="terminal-face-preview">
                          <img
                            src={faceCandidate.previewUrl}
                            alt={`Captured face matched to ${faceCandidate.full_name}`}
                          />
                          {faceCandidate.face_box && (
                            <svg
                              className="terminal-face-preview__box"
                              viewBox={`0 0 ${faceCandidate.face_box.frame_width} ${faceCandidate.face_box.frame_height}`}
                              preserveAspectRatio="none"
                              aria-hidden="true"
                            >
                              <rect
                                x={faceCandidate.face_box.x}
                                y={faceCandidate.face_box.y}
                                width={faceCandidate.face_box.width}
                                height={faceCandidate.face_box.height}
                                rx="4"
                              />
                            </svg>
                          )}
                          <span className="terminal-face-preview__name">
                            {faceCandidate.full_name}
                          </span>
                        </div>
                        <h2 id="terminal-confirmation-title">Are you {faceCandidate.full_name}?</h2>
                        <p>
                          {faceCandidate.kind === "instructor"
                            ? `${faceCandidate.instructor_type} identity detected for this lecture.`
                            : "Student identity detected for this course."}
                          {" "}Confirm only if this is you.
                        </p>
                        <div className="terminal-confirmation__actions">
                          <button
                            type="button"
                            className="terminal-button terminal-button--primary"
                            onClick={handleConfirmCandidate}
                            disabled={!cameraReady || actionLoading}
                          >
                            {actionLoading
                              ? "Verifying…"
                              : faceCandidate.kind === "instructor"
                                ? "Yes, start lecture"
                                : "Yes, record attendance"}
                          </button>
                          <button
                            type="button"
                            className="terminal-button terminal-button--secondary"
                            onClick={handleRejectCandidate}
                            disabled={actionLoading}
                          >
                            No, that’s not me — retry
                          </button>
                        </div>
                        <p className="terminal-confirmation__help">
                          If recognition keeps failing, ask staff for manual attendance.
                        </p>
                      </aside>
                    ) : (
                      <aside className="terminal-guidance">
                        <span className="terminal-guidance__eyebrow">
                          {waitingForInstructor ? "LECTURER CHECK-IN" : "ATTENDANCE"}
                        </span>
                        <h2>
                          {waitingForInstructor
                            ? "Start your lecture"
                            : "Step in to check in"}
                        </h2>
                        <p>
                          {waitingForInstructor
                            ? "The assigned lecturer can verify by face or use their ID and password."
                            : "Face the camera and hold still. We’ll confirm your identity before recording attendance."}
                        </p>
                        {attendanceTiming && (
                          <div className={`terminal-attendance-timing${attendanceTiming.isLate ? " terminal-attendance-timing--late" : ""}`}>
                            <span>IF YOU CHECK IN NOW</span>
                            <strong>{attendanceTiming.isLate ? "Late" : "Present · on time"}</strong>
                            <span className="terminal-attendance-timing__countdown">
                              <Clock3 size={16} />
                              {attendanceTiming.isLate
                                ? "Late cutoff has passed"
                                : `Late in ${formatCountdown(attendanceTiming.remainingMilliseconds)}`}
                            </span>
                          </div>
                        )}
                        {!manualInstructorFormOpen && (
                          <button
                            type="button"
                            className="terminal-button terminal-button--primary terminal-checkin-button"
                            onClick={handleDetectFace}
                            disabled={!cameraReady || detecting || actionLoading}
                          >
                            <Camera size={19} />
                            {detecting ? "Detecting face…" : "Detect face"}
                          </button>
                        )}
                        {waitingForInstructor && !manualInstructorFormOpen && (
                          <button
                            type="button"
                            className="terminal-button terminal-button--secondary terminal-checkin-button"
                            onClick={() => {
                              setManualInstructorFormOpen(true);
                              setScanPaused(true);
                              setScanMessage("");
                            }}
                            disabled={actionLoading}
                          >
                            Check in with instructor ID and password
                          </button>
                        )}
                        {manualInstructorFormOpen && waitingForInstructor && (
                          <form
                            className="terminal-manual-instructor"
                            onSubmit={handleManualInstructorCheckIn}
                          >
                            <label>
                              Lecturer ID or username
                              <input
                                type="text"
                                autoComplete="username"
                                value={manualInstructorId}
                                onChange={(event) => setManualInstructorId(event.target.value)}
                                required
                              />
                            </label>
                            <label>
                              Password
                              <input
                                type="password"
                                autoComplete="current-password"
                                value={manualInstructorPassword}
                                onChange={(event) => setManualInstructorPassword(event.target.value)}
                                required
                              />
                            </label>
                            <button
                              type="submit"
                              className="terminal-button terminal-button--primary"
                              disabled={actionLoading}
                            >
                              {actionLoading ? "Verifying…" : "Verify and start lecture"}
                            </button>
                            <button
                              type="button"
                              className="terminal-button terminal-button--secondary"
                              onClick={() => {
                                setManualInstructorFormOpen(false);
                                setManualInstructorId("");
                                setManualInstructorPassword("");
                                setScanPaused(false);
                              }}
                              disabled={actionLoading}
                            >
                              Cancel
                            </button>
                          </form>
                        )}
                        {!waitingForInstructor && (
                          <p className="terminal-manual-help">
                            Can’t check in? Ask staff to record your attendance manually.
                          </p>
                        )}
                        {!waitingForInstructor && (
                          endConfirmation ? (
                            <div className="terminal-end-confirm">
                              <strong>End this lecture?</strong>
                              <p>Students will no longer be able to check in.</p>
                              <div>
                                <button type="button" className="terminal-button terminal-button--secondary" onClick={() => setEndConfirmation(false)}>Keep open</button>
                                <button type="button" className="terminal-button terminal-button--danger" onClick={handleEndSession} disabled={actionLoading}>End lecture</button>
                              </div>
                            </div>
                          ) : (
                            <button type="button" className="terminal-end-link" onClick={() => setEndConfirmation(true)}>End lecture early</button>
                          )
                        )}
                      </aside>
                    )}
                  </div>
                )}
              </section>
            ) : (
              <section className="terminal-schedule">
                <div className="terminal-schedule__heading">
                  <div>
                    <span className="terminal-eyebrow">HALL SCHEDULE</span>
                    <h1>Today’s lectures</h1>
                    <p>Attendance opens at the scheduled lecture time, so students can check in before the instructor arrives.</p>
                  </div>
                  <button type="button" className="terminal-refresh" onClick={loadTerminalView}>
                    <RefreshCw size={17} /> Refresh
                  </button>
                </div>
                {schedule.length === 0 ? (
                  <div className="terminal-empty">
                    <Clock3 size={28} />
                    <h2>No lectures scheduled today</h2>
                    <p>This hall has no active timetable slots for today.</p>
                  </div>
                ) : (
                  <div className="terminal-schedule__list">
                    {schedule.map((slot) => (
                      <article className="terminal-slot" key={slot.slot_id}>
                        <div className="terminal-slot__time">{slot.start_time}<span>{slot.end_time}</span></div>
                        <div className="terminal-slot__details">
                          <strong>{slot.course_code} <span>{slot.course_name}</span></strong>
                          <p>{slot.instructor_name} · {slot.instructor_type}</p>
                        </div>
                        {slot.session_status === "Completed" || slot.session_status === "Cancelled" ? (
                          <span className="terminal-slot__status">Ended</span>
                        ) : slot.is_current ? (
                          <button
                            type="button"
                            className="terminal-button terminal-button--primary"
                            onClick={() => handleOpenAttendance(slot)}
                            disabled={pageLoading}
                          >
                            Open attendance
                          </button>
                        ) : slot.session_status === "Active" ? (
                          <span className="terminal-slot__status">Session active</span>
                        ) : (
                          <span className="terminal-slot__status">Not in scheduled time</span>
                        )}
                      </article>
                    ))}
                  </div>
                )}
              </section>
            )}
          </>
        )}
      </main>
    </div>
  );
}
