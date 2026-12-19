import { useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import { Compass, Loader2, LockKeyhole, UserPlus } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { useToast } from '../contexts/ToastContext';
import { ErrorBanner } from '../components/FeedbackStates';

const loginSchema = z.object({
  email: z.string().email('Enter a valid email address'),
  password: z.string().min(1, 'Password is required'),
});

const registerSchema = z.object({
  full_name: z.string().trim().min(2, 'Full name must be at least 2 characters').max(120),
  email: z.string().email('Enter a valid email address'),
  password: z
    .string()
    .min(8, 'Password must be at least 8 characters')
    .max(128, 'Password is too long'),
});

type LoginFormValues = z.infer<typeof loginSchema>;
type RegisterFormValues = z.infer<typeof registerSchema>;

export function LoginRegisterPage() {
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [submitError, setSubmitError] = useState<unknown>(null);
  const { isAuthenticated, isLoading, isLocalSingleUserMode, login, register } = useAuth();
  const { pushToast } = useToast();
  const navigate = useNavigate();
  const location = useLocation();

  const destination =
    (location.state as { from?: string } | null)?.from || '/dashboard';

  useEffect(() => {
    if (!isLoading && isAuthenticated) {
      navigate(destination, { replace: true });
    }
  }, [isAuthenticated, isLoading, navigate, destination]);

  const loginForm = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: '', password: '' },
  });

  const registerForm = useForm<RegisterFormValues>({
    resolver: zodResolver(registerSchema),
    defaultValues: { full_name: '', email: '', password: '' },
  });

  const handleLogin = loginForm.handleSubmit(async (values) => {
    setSubmitError(null);
    try {
      await login(values.email, values.password);
      pushToast({ title: 'Signed in', variant: 'success' });
      navigate(destination, { replace: true });
    } catch (err) {
      setSubmitError(err);
    }
  });

  const handleRegister = registerForm.handleSubmit(async (values) => {
    setSubmitError(null);
    try {
      await register(values.email, values.full_name, values.password);
      pushToast({
        title: 'Workspace ready',
        message: 'Your personal research workspace has been created.',
        variant: 'success',
      });
      navigate(destination, { replace: true });
    } catch (err) {
      setSubmitError(err);
    }
  });

  return (
    <div className="min-h-screen bg-[#faf9f6] flex flex-col justify-center px-4 py-10">
      <div className="mx-auto w-full max-w-4xl grid gap-8 lg:grid-cols-[1.05fr_0.95fr] items-center">
        {/* Editorial intro panel */}
        <section className="space-y-5 pr-2">
          <div className="inline-flex items-center gap-2 rounded-full border border-stone-200 bg-white px-3 py-1 text-xs font-medium text-stone-700">
            <Compass className="h-3.5 w-3.5 text-teal-700" />
            Evidence-first research studio
          </div>
          <h1 className="text-3xl sm:text-4xl font-semibold tracking-tight text-stone-900">
            Multi-agent investigation with verifiable citations.
          </h1>
          <p className="text-sm leading-relaxed text-stone-600">
            Upload internal briefs and source PDFs, dispatch supervised or autonomous CrewAI
            research teams, track every tool call live, and verify grounding scores before export.
          </p>
          <dl className="grid grid-cols-2 gap-4 pt-2 border-t border-stone-200">
            <div>
              <dt className="text-xs font-medium uppercase tracking-wider text-stone-500">
                Corpus Isolation
              </dt>
              <dd className="mt-1 text-sm text-stone-800">
                Workspace &amp; private document scoping with cloud-LLM privacy guards.
              </dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wider text-stone-500">
                QA &amp; Approval Gates
              </dt>
              <dd className="mt-1 text-sm text-stone-800">
                Iterative self-correction loops paired with reviewer plan/report sign-off.
              </dd>
            </div>
          </dl>
          {isLocalSingleUserMode && (
            <p className="rounded-lg border border-teal-200 bg-teal-50/70 px-3 py-2 text-xs text-teal-900">
              Local single-user mode is active. Refreshing your profile automatically if a session
              exists.
            </p>
          )}
        </section>

        {/* Auth card */}
        <section className="rounded-2xl border border-stone-200 bg-white p-6 shadow-xs">
          <div className="flex rounded-lg bg-stone-100 p-1 mb-5" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'login'}
              onClick={() => {
                setMode('login');
                setSubmitError(null);
              }}
              className={`flex-1 inline-flex items-center justify-center gap-1.5 rounded-md px-3 py-2 text-sm font-medium transition ${
                mode === 'login'
                  ? 'bg-white text-stone-900 shadow-xs'
                  : 'text-stone-600 hover:text-stone-900'
              }`}
            >
              <LockKeyhole className="h-3.5 w-3.5" />
              Sign in
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'register'}
              onClick={() => {
                setMode('register');
                setSubmitError(null);
              }}
              className={`flex-1 inline-flex items-center justify-center gap-1.5 rounded-md px-3 py-2 text-sm font-medium transition ${
                mode === 'register'
                  ? 'bg-white text-stone-900 shadow-xs'
                  : 'text-stone-600 hover:text-stone-900'
              }`}
            >
              <UserPlus className="h-3.5 w-3.5" />
              Create account
            </button>
          </div>

          {submitError ? (
            <div className="mb-4">
              <ErrorBanner error={submitError} fallbackMessage="Authentication request failed" />
            </div>
          ) : null}

          {mode === 'login' ? (
            <form onSubmit={handleLogin} className="space-y-4" noValidate>
              <div>
                <label
                  htmlFor="login-email"
                  className="block text-xs font-medium text-stone-700 mb-1"
                >
                  Email address
                </label>
                <input
                  id="login-email"
                  type="email"
                  autoComplete="email"
                  {...loginForm.register('email')}
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900 focus:border-teal-600 focus:outline-none"
                  placeholder="researcher@example.com"
                />
                {loginForm.formState.errors.email && (
                  <p className="mt-1 text-xs text-rose-700">
                    {loginForm.formState.errors.email.message}
                  </p>
                )}
              </div>

              <div>
                <label
                  htmlFor="login-password"
                  className="block text-xs font-medium text-stone-700 mb-1"
                >
                  Password
                </label>
                <input
                  id="login-password"
                  type="password"
                  autoComplete="current-password"
                  {...loginForm.register('password')}
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900 focus:border-teal-600 focus:outline-none"
                  placeholder="••••••••"
                />
                {loginForm.formState.errors.password && (
                  <p className="mt-1 text-xs text-rose-700">
                    {loginForm.formState.errors.password.message}
                  </p>
                )}
              </div>

              <button
                type="submit"
                disabled={loginForm.formState.isSubmitting}
                className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-stone-900 px-4 py-2.5 text-sm font-medium text-white hover:bg-stone-800 disabled:opacity-60 cursor-pointer"
              >
                {loginForm.formState.isSubmitting && (
                  <Loader2 className="h-4 w-4 animate-spin" />
                )}
                Sign in to studio
              </button>
            </form>
          ) : (
            <form onSubmit={handleRegister} className="space-y-4" noValidate>
              <div>
                <label
                  htmlFor="register-name"
                  className="block text-xs font-medium text-stone-700 mb-1"
                >
                  Full name
                </label>
                <input
                  id="register-name"
                  type="text"
                  autoComplete="name"
                  {...registerForm.register('full_name')}
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900 focus:border-teal-600 focus:outline-none"
                  placeholder="Ada Lovelace"
                />
                {registerForm.formState.errors.full_name && (
                  <p className="mt-1 text-xs text-rose-700">
                    {registerForm.formState.errors.full_name.message}
                  </p>
                )}
              </div>

              <div>
                <label
                  htmlFor="register-email"
                  className="block text-xs font-medium text-stone-700 mb-1"
                >
                  Email address
                </label>
                <input
                  id="register-email"
                  type="email"
                  autoComplete="email"
                  {...registerForm.register('email')}
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900 focus:border-teal-600 focus:outline-none"
                  placeholder="ada@lab.org"
                />
                {registerForm.formState.errors.email && (
                  <p className="mt-1 text-xs text-rose-700">
                    {registerForm.formState.errors.email.message}
                  </p>
                )}
              </div>

              <div>
                <label
                  htmlFor="register-password"
                  className="block text-xs font-medium text-stone-700 mb-1"
                >
                  Password
                </label>
                <input
                  id="register-password"
                  type="password"
                  autoComplete="new-password"
                  {...registerForm.register('password')}
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm text-stone-900 focus:border-teal-600 focus:outline-none"
                  placeholder="Minimum 8 characters"
                />
                {registerForm.formState.errors.password && (
                  <p className="mt-1 text-xs text-rose-700">
                    {registerForm.formState.errors.password.message}
                  </p>
                )}
              </div>

              <button
                type="submit"
                disabled={registerForm.formState.isSubmitting}
                className="w-full inline-flex items-center justify-center gap-2 rounded-lg bg-teal-700 px-4 py-2.5 text-sm font-medium text-white hover:bg-teal-800 disabled:opacity-60 cursor-pointer"
              >
                {registerForm.formState.isSubmitting && (
                  <Loader2 className="h-4 w-4 animate-spin" />
                )}
                Create workspace account
              </button>
            </form>
          )}
        </section>
      </div>
    </div>
  );
}
