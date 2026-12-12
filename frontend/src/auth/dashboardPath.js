export function getDashboardPath(role) {
    if (role === "Admin") return "/admin";
    if (role === "Lecturer" || role === "TA") return "/lecturer/schedule";
    return "/access-denied";
}

export function getLoginDestination(role, requestedPath) {
    const allowedPath = role === "Admin"
        ? "/admin"
        : role === "Lecturer" || role === "TA"
            ? "/lecturer"
            : null;
    const canResumePath = allowedPath && (
        requestedPath === allowedPath
        || requestedPath?.startsWith(`${allowedPath}/`)
    );

    return canResumePath ? requestedPath : getDashboardPath(role);
}
