import React, { useState } from 'react';
import { Link, NavLink, useNavigate } from 'react-router-dom';
import {
  CheckSquare,
  FileText,
  History,
  LayoutDashboard,
  LogOut,
  Menu,
  Plus,
  Settings,
  Sparkles,
  X,
} from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';

export function AppShell({ children }: { children: React.ReactNode }) {
  const { user, workspaces, activeWorkspace, setActiveWorkspace, logout, isLocalSingleUserMode } =
    useAuth();
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const navigate = useNavigate();

  const navItems = [
    { to: '/', label: 'Dashboard', icon: LayoutDashboard, end: true },
    { to: '/runs/new', label: 'New research', icon: Sparkles },
    { to: '/documents', label: 'Documents', icon: FileText },
    { to: '/approvals', label: 'Approvals', icon: CheckSquare },
    { to: '/history', label: 'History', icon: History },
    { to: '/settings', label: 'Settings', icon: Settings },
  ];

  const handleLogout = async () => {
    await logout();
    navigate('/login');
  };

  const renderNavLinks = (onNavigate?: () => void) => (
    <nav aria-label="Primary navigation" className="flex flex-1 flex-col gap-1 px-3 py-4">
      {navItems.map((item) => {
        const Icon = item.icon;
        return (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            onClick={onNavigate}
            className={({ isActive }) =>
              `flex items-center gap-2.5 rounded-md px-3 py-2 text-sm font-medium transition-colors ${
                isActive
                  ? 'bg-[#EFF6FF] text-[#1D4ED8]'
                  : 'text-[#475467] hover:bg-[#F0F2F6] hover:text-[#101828]'
              }`
            }
          >
            <Icon className="h-4 w-4 shrink-0" />
            <span>{item.label}</span>
          </NavLink>
        );
      })}
    </nav>
  );

  return (
    <div className="flex min-h-screen bg-[#F7F8FA] text-[#101828]">
      {/* Desktop persistent left rail (240px) */}
      <aside className="hidden w-60 shrink-0 flex-col border-r border-[#E4E7EC] bg-white lg:flex">
        <div className="flex h-14 items-center border-b border-[#E4E7EC] px-4">
          <Link to="/" className="flex items-center gap-2 text-sm font-semibold text-[#101828]">
            <span className="flex h-7 w-7 items-center justify-center rounded-md bg-[#1D4ED8] text-xs font-bold text-white">
              AR
            </span>
            <span>Research Studio</span>
          </Link>
        </div>
        {renderNavLinks()}
        <div className="border-t border-[#E4E7EC] p-3 text-xs text-[#475467]">
          <p className="font-medium text-[#101828]">{user?.full_name}</p>
          <p className="mt-0.5 truncate">{user?.email}</p>
          <p className="mt-1 inline-block rounded bg-[#F0F2F6] px-1.5 py-0.5 font-mono text-[11px] text-[#475467]">
            {user?.role}
          </p>
        </div>
      </aside>

      {/* Mobile drawer */}
      {mobileNavOpen ? (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-[#101828]/40"
            onClick={() => setMobileNavOpen(false)}
          />
          <div className="relative z-50 flex w-64 flex-col bg-white shadow-lg">
            <div className="flex h-14 items-center justify-between border-b border-[#E4E7EC] px-4">
              <span className="text-sm font-semibold text-[#101828]">Research Studio</span>
              <button
                type="button"
                aria-label="Close navigation"
                onClick={() => setMobileNavOpen(false)}
                className="rounded p-1 text-[#475467] hover:bg-[#F0F2F6]"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            {renderNavLinks(() => setMobileNavOpen(false))}
          </div>
        </div>
      ) : null}

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top bar (56px) */}
        <header className="flex h-14 items-center justify-between gap-3 border-b border-[#E4E7EC] bg-white px-4 lg:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              aria-label="Open navigation"
              onClick={() => setMobileNavOpen(true)}
              className="rounded-md p-1.5 text-[#475467] hover:bg-[#F0F2F6] lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>

            {workspaces.length > 0 ? (
              <div className="flex items-center gap-2">
                <label htmlFor="workspace-select" className="sr-only">
                  Active Workspace
                </label>
                <select
                  id="workspace-select"
                  value={activeWorkspace?.id || ''}
                  onChange={(e) => setActiveWorkspace(e.target.value)}
                  className="rounded-md border border-[#E4E7EC] bg-[#F7F8FA] px-2.5 py-1.5 text-xs font-medium text-[#101828] focus:border-[#1D4ED8] focus:outline-none"
                >
                  {workspaces.map((ws) => (
                    <option key={ws.id} value={ws.id}>
                      {ws.name} ({ws.workspace_role})
                    </option>
                  ))}
                </select>
              </div>
            ) : null}

            {isLocalSingleUserMode ? (
              <span className="hidden rounded border border-[#FDE68A] bg-[#FEF3C7] px-2 py-0.5 text-xs font-medium text-[#B45309] sm:inline-block">
                Local dev mode
              </span>
            ) : null}
          </div>

          <div className="flex items-center gap-2">
            <Link
              to="/runs/new"
              className="inline-flex items-center gap-1.5 rounded-md bg-[#1D4ED8] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#1E40AF]"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>New research</span>
            </Link>
            {!isLocalSingleUserMode ? (
              <button
                type="button"
                onClick={handleLogout}
                title="Sign out"
                className="inline-flex items-center gap-1.5 rounded-md border border-[#E4E7EC] bg-white px-2.5 py-1.5 text-xs font-medium text-[#475467] hover:bg-[#F0F2F6] hover:text-[#101828]"
              >
                <LogOut className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Sign out</span>
              </button>
            ) : null}
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1440px] flex-1 p-4 lg:p-6">{children}</main>
      </div>
    </div>
  );
}
