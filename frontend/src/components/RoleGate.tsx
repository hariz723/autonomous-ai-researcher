import React from 'react';
import { ShieldAlert } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import type { UserRole } from '../types/api';

export function RoleGate({
  allowedRoles,
  children,
  fallback,
}: {
  allowedRoles: UserRole[];
  children: React.ReactNode;
  fallback?: React.ReactNode;
}) {
  const { user } = useAuth();

  if (!user || !allowedRoles.includes(user.role)) {
    if (fallback !== undefined) {
      return <>{fallback}</>;
    }
    return (
      <div className="rounded-lg border border-[#E4E7EC] bg-white p-6 text-center">
        <ShieldAlert className="mx-auto h-8 w-8 text-[#B45309]" />
        <h2 className="mt-2 text-base font-semibold text-[#101828]">Access Restricted</h2>
        <p className="mt-1 text-sm text-[#475467]">
          This section requires one of the following roles: {allowedRoles.join(', ')}.
        </p>
      </div>
    );
  }

  return <>{children}</>;
}
