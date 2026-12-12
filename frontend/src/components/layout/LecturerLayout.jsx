import { NavLink, Outlet } from "react-router";
import { CalendarDays, GraduationCap, LogOut } from "lucide-react";
import useAuth from "../../auth/useAuth";

export default function LecturerLayout() {
    const { user, logout } = useAuth();

    return (
        <div className="app-shell lecturer-shell">
            <aside className="sidebar lecturer-sidebar">
                <div className="sidebar__brand">
                    <span className="sidebar__logo"><GraduationCap size={18} /></span>
                    <span className="sidebar__brand-text">Intelligent Attendance</span>
                </div>
                <nav className="sidebar__nav" aria-label="Lecturer navigation">
                    <div className="nav-group-label">TEACHING</div>
                    <NavLink
                        to="/lecturer/schedule"
                        className={({ isActive }) => isActive ? "nav-item is-active" : "nav-item"}
                    >
                        <CalendarDays className="nav-item__icon" size={18} />
                        <span className="nav-item__label">Weekly schedule</span>
                    </NavLink>
                </nav>
                <div className="sidebar__footer">
                    <div className="sidebar__account">{user?.full_name}</div>
                    <button
                        type="button"
                        className="nav-item sidebar__logout"
                        onClick={logout}
                        title="Sign out"
                    >
                        <LogOut className="nav-item__icon" size={18} />
                        <span className="nav-item__label">Sign out</span>
                    </button>
                </div>
            </aside>
            <div className="app-main">
                <header className="topbar">
                    <span className="topbar__title">Lecturer Dashboard</span>
                    <span className="topbar__spacer" />
                    <span className="lecturer-topbar__name">{user?.full_name}</span>
                </header>
                <Outlet />
            </div>
        </div>
    );
}
