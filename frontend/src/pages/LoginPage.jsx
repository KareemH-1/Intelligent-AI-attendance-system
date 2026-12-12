import { useEffect, useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";
import useAuth from "../auth/useAuth";
import { getDashboardPath, getLoginDestination } from "../auth/dashboardPath";
import terminalApi, { TERMINAL_TOKEN_KEY } from "../services/terminalApi";

function getErrorMessage(error, fallback) {
    const detail = error?.response?.data?.detail;
    return typeof detail === "string" ? detail : fallback;
}

export default function LoginPage() {
    const { user, loading, login } = useAuth();
    const location = useLocation();
    const navigate = useNavigate();
    const [loginType, setLoginType] = useState(() =>
        new URLSearchParams(location.search).get("tab") === "terminal"
            ? "terminal"
            : "account",
    );
    const [identifier, setIdentifier] = useState("");
    const [password, setPassword] = useState("");
    const [errorMessage, setErrorMessage] = useState("");
    const [submitting, setSubmitting] = useState(false);
    const [terminalCode, setTerminalCode] = useState("");
    const [terminalPassword, setTerminalPassword] = useState("");
    const [terminalError, setTerminalError] = useState("");
    const [terminalSubmitting, setTerminalSubmitting] = useState(false);

    useEffect(() => {
        if (!user) return;
        if (user.must_change_password) {
            navigate("/change-password", { replace: true });
        } else {
            navigate(getDashboardPath(user.role), { replace: true });
        }
    }, [user, navigate]);

    if (loading) {
        return <main className="auth-page"><p>Checking your session...</p></main>;
    }
    if (user) return <Navigate to="/" replace />;

    const handleSubmit = async (event) => {
        event.preventDefault();
        setErrorMessage("");
        setSubmitting(true);
        try {
            const authenticatedUser = await login(identifier.trim(), password);
            if (authenticatedUser.must_change_password) {
                navigate("/change-password", { replace: true });
            } else {
                navigate(
                    getLoginDestination(
                        authenticatedUser.role,
                        location.state?.from?.pathname,
                    ),
                    { replace: true },
                );
            }
        } catch (error) {
            setErrorMessage(
                getErrorMessage(error, "Unable to sign in. Please try again."),
            );
        } finally {
            setSubmitting(false);
        }
    };

    const handleTerminalSubmit = async (event) => {
        event.preventDefault();
        setTerminalError("");
        setTerminalSubmitting(true);
        try {
            const response = await terminalApi.post("/terminal/auth", {
                terminal_code: terminalCode.trim(),
                password: terminalPassword,
            });
            sessionStorage.setItem(
                TERMINAL_TOKEN_KEY,
                response.data.access_token,
            );
            setTerminalPassword("");
            navigate("/terminal", { replace: true });
        } catch (error) {
            setTerminalError(
                getErrorMessage(
                    error,
                    "Unable to sign in to this hall terminal. Please try again.",
                ),
            );
        } finally {
            setTerminalSubmitting(false);
        }
    };

    return (
        <main className={`auth-page${loginType === "terminal" ? " auth-page--terminal" : ""}`}>
            <section className={`card auth-card${loginType === "terminal" ? " auth-card--terminal" : ""}`}>
                <header className="auth-card__header">
                    <h1 className="page-header__title">
                        {loginType === "terminal" ? "Hall terminal sign in" : "Sign in"}
                    </h1>
                    <p className="page-header__subtitle">
                        {loginType === "terminal"
                            ? "Use the hall name or terminal code and its password."
                            : "Intelligent Attendance System"}
                    </p>
                </header>
                <div className="auth-tabs" role="tablist" aria-label="Sign-in type">
                    <button
                        id="account-login-tab"
                        className="auth-tabs__button"
                        type="button"
                        role="tab"
                        tabIndex={loginType === "account" ? 0 : -1}
                        aria-selected={loginType === "account"}
                        aria-controls="account-login-panel"
                        onKeyDown={(event) => {
                            if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
                                event.preventDefault();
                                const nextType =
                                    loginType === "account" ? "terminal" : "account";
                                setLoginType(nextType);
                                event.currentTarget.parentElement
                                    ?.querySelector(`[data-login-tab="${nextType}"]`)
                                    ?.focus();
                            }
                        }}
                        data-login-tab="account"
                        onClick={() => {
                            setLoginType("account");
                            setErrorMessage("");
                            setTerminalError("");
                        }}
                    >
                        Account login
                    </button>
                    <button
                        id="terminal-login-tab"
                        className="auth-tabs__button"
                        type="button"
                        role="tab"
                        tabIndex={loginType === "terminal" ? 0 : -1}
                        aria-selected={loginType === "terminal"}
                        aria-controls="terminal-login-panel"
                        onKeyDown={(event) => {
                            if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
                                event.preventDefault();
                                const nextType =
                                    loginType === "terminal" ? "account" : "terminal";
                                setLoginType(nextType);
                                event.currentTarget.parentElement
                                    ?.querySelector(`[data-login-tab="${nextType}"]`)
                                    ?.focus();
                            }
                        }}
                        data-login-tab="terminal"
                        onClick={() => {
                            setLoginType("terminal");
                            setErrorMessage("");
                            setTerminalError("");
                        }}
                    >
                        Hall terminal
                    </button>
                </div>
                <form
                    id="account-login-panel"
                    className="auth-form auth-tab-panel"
                    role="tabpanel"
                    aria-labelledby="account-login-tab"
                    hidden={loginType !== "account"}
                    onSubmit={handleSubmit}
                >
                    {errorMessage && <div className="alert alert--error" role="alert">{errorMessage}</div>}
                    <label className="form-field">
                        <span>University ID or email</span>
                        <input
                            className="input"
                            autoComplete="username"
                            maxLength={150}
                            placeholder="Enter your university ID or email"
                            value={identifier}
                            onChange={(event) => setIdentifier(event.target.value)}
                            required
                        />
                    </label>
                    <label className="form-field">
                        <span>Password</span>
                        <input
                            className="input"
                            type="password"
                            autoComplete="current-password"
                            value={password}
                            onChange={(event) => setPassword(event.target.value)}
                            required
                        />
                    </label>
                    <button className="btn btn--primary btn--block" type="submit" disabled={submitting}>
                        {submitting ? "Signing in..." : "Sign in"}
                    </button>
                </form>
                <form
                    id="terminal-login-panel"
                    className="auth-form auth-tab-panel"
                    role="tabpanel"
                    aria-labelledby="terminal-login-tab"
                    hidden={loginType !== "terminal"}
                    onSubmit={handleTerminalSubmit}
                >
                    {terminalError && <div className="alert alert--error" role="alert">{terminalError}</div>}
                    <label className="form-field">
                        <span>Hall name or terminal code</span>
                        <input
                            className="input"
                            autoComplete="username"
                            maxLength={50}
                            placeholder="For example, G201 or HALL-1"
                            value={terminalCode}
                            onChange={(event) => setTerminalCode(event.target.value)}
                            required
                        />
                    </label>
                    <label className="form-field">
                        <span>Terminal password</span>
                        <input
                            className="input"
                            type="password"
                            autoComplete="current-password"
                            value={terminalPassword}
                            onChange={(event) => setTerminalPassword(event.target.value)}
                            required
                        />
                    </label>
                    <button className="btn btn--primary btn--block" type="submit" disabled={terminalSubmitting}>
                        {terminalSubmitting ? "Signing in..." : "Sign in to hall terminal"}
                    </button>
                </form>
            </section>
        </main>
    );
}
