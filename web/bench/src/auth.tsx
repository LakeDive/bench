import { createContext, ReactNode, useContext, useEffect, useState } from 'react';

export interface AuthUser {
  login: string;
  name?: string | null;
  avatar_url?: string | null;
  provider?: 'github' | 'gitlab';
}

interface AuthContextValue {
  user: AuthUser | null;
  loading: boolean;
  available: boolean;
  provider: 'github' | 'gitlab';
  loginUrl: (next?: string) => string;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue>({
  user: null,
  loading: false,
  available: false,
  provider: 'github',
  loginUrl: (next = '/my-runs') => `/api/auth/login?next=${encodeURIComponent(next)}`,
  logout: async () => {},
});

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);
  const [available, setAvailable] = useState(false);
  const [provider, setProvider] = useState<'github' | 'gitlab'>('github');

  useEffect(() => {
    let cancelled = false;
    fetch('/api/auth/me', { credentials: 'same-origin' })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const ct = res.headers.get('content-type') || '';
        if (!ct.includes('application/json')) throw new Error('Non-JSON response');
        return res.json();
      })
      .then((data: { authenticated?: boolean; login?: string; name?: string | null; avatar_url?: string | null; provider?: 'github' | 'gitlab' }) => {
        if (cancelled) return;
        setAvailable(true);
        if (data.provider === 'gitlab' || data.provider === 'github') setProvider(data.provider);
        if (data.authenticated && data.login) {
          setUser({ login: data.login, name: data.name, avatar_url: data.avatar_url, provider: data.provider });
        } else {
          setUser(null);
        }
        setLoading(false);
      })
      .catch(() => {
        if (!cancelled) {
          setAvailable(false);
          setUser(null);
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const logout = async () => {
    try {
      await fetch('/api/auth/logout', { method: 'POST', credentials: 'same-origin' });
    } catch {
      // ignore
    }
    setUser(null);
  };

  const loginUrl = (next = '/my-runs') => `/api/auth/login?next=${encodeURIComponent(next)}`;

  return (
    <AuthContext.Provider value={{ user, loading, available, provider, loginUrl, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  return useContext(AuthContext);
}
