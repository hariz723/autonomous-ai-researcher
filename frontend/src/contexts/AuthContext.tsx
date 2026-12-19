import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  getStoredRefreshToken,
  getStoredWorkspaceId,
  refreshAccessTokenSingleFlight,
  registerUnauthorizedHandler,
  setAccessToken,
  setStoredRefreshToken,
  setStoredWorkspaceId,
} from '../api/client';
import { authApi } from '../api/endpoints';
import type { UserProfileResponse, WorkspaceSummary } from '../types/api';

interface AuthContextValue {
  user: UserProfileResponse | null;
  workspaces: WorkspaceSummary[];
  activeWorkspace: WorkspaceSummary | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  isLocalSingleUserMode: boolean;
  canReview: boolean;
  isAdmin: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (email: string, fullName: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  setActiveWorkspace: (workspaceId: string) => void;
  refreshProfile: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<UserProfileResponse | null>(null);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string | null>(() =>
    getStoredWorkspaceId(),
  );
  const [isLoading, setIsLoading] = useState(true);
  const [isLocalSingleUserMode, setIsLocalSingleUserMode] = useState(false);

  const syncWorkspaceSelection = useCallback((profile: UserProfileResponse) => {
    const stored = getStoredWorkspaceId();
    const matched = profile.workspaces.find((w) => w.id === stored) || profile.workspaces[0] || null;
    if (matched) {
      setActiveWorkspaceId(matched.id);
      setStoredWorkspaceId(matched.id);
    } else {
      setActiveWorkspaceId(null);
      setStoredWorkspaceId(null);
    }
  }, []);

  const refreshProfile = useCallback(async () => {
    const profile = await authApi.getMe();
    setUser(profile);
    syncWorkspaceSelection(profile);
  }, [syncWorkspaceSelection]);

  const clearAuthState = useCallback(() => {
    setAccessToken(null);
    setStoredRefreshToken(null);
    setStoredWorkspaceId(null);
    setUser(null);
    setActiveWorkspaceId(null);
    setIsLocalSingleUserMode(false);
    queryClient.clear();
  }, [queryClient]);

  useEffect(() => {
    registerUnauthorizedHandler(clearAuthState);
    return () => registerUnauthorizedHandler(null);
  }, [clearAuthState]);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const refreshTok = getStoredRefreshToken();
        if (refreshTok) {
          const newAccess = await refreshAccessTokenSingleFlight();
          if (newAccess) {
            const profile = await authApi.getMe();
            if (active) {
              setUser(profile);
              syncWorkspaceSelection(profile);
              setIsLocalSingleUserMode(false);
            }
            return;
          }
        }
        // Probe /users/me without token: succeeds only when AUTH_MODE=local_single_user
        const localProfile = await authApi.getMe();
        if (active) {
          setUser(localProfile);
          syncWorkspaceSelection(localProfile);
          setIsLocalSingleUserMode(true);
        }
      } catch {
        if (active) {
          setUser(null);
        }
      } finally {
        if (active) {
          setIsLoading(false);
        }
      }
    })();

    return () => {
      active = false;
    };
  }, [syncWorkspaceSelection]);

  const login = useCallback(
    async (email: string, password: string) => {
      const pair = await authApi.login({ email, password });
      setAccessToken(pair.access_token);
      setStoredRefreshToken(pair.refresh_token);
      setIsLocalSingleUserMode(false);
      await refreshProfile();
    },
    [refreshProfile],
  );

  const register = useCallback(
    async (email: string, fullName: string, password: string) => {
      await authApi.register({ email, full_name: fullName, password });
      await login(email, password);
    },
    [login],
  );

  const logout = useCallback(async () => {
    const rt = getStoredRefreshToken();
    try {
      if (rt) {
        await authApi.logout(rt);
      }
    } catch {
      // Clear local session regardless of server logout failure
    } finally {
      clearAuthState();
    }
  }, [clearAuthState]);

  const setActiveWorkspace = useCallback(
    (workspaceId: string) => {
      setActiveWorkspaceId(workspaceId);
      setStoredWorkspaceId(workspaceId);
      queryClient.invalidateQueries();
    },
    [queryClient],
  );

  const workspaces = user?.workspaces || [];
  const activeWorkspace = useMemo(
    () => workspaces.find((w) => w.id === activeWorkspaceId) || workspaces[0] || null,
    [workspaces, activeWorkspaceId],
  );

  const canReview = Boolean(
    user && (user.role === 'reviewer' || user.role === 'admin' || user.role === 'researcher'),
  );
  const isAdmin = user?.role === 'admin';

  return (
    <AuthContext.Provider
      value={{
        user,
        workspaces,
        activeWorkspace,
        isLoading,
        isAuthenticated: Boolean(user),
        isLocalSingleUserMode,
        canReview,
        isAdmin,
        login,
        register,
        logout,
        setActiveWorkspace,
        refreshProfile,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return ctx;
}
