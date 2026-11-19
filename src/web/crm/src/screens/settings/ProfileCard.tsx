import { useEffect, useState, type FormEvent } from 'react';
import { Pencil } from 'lucide-react';
import { Btn, useToast } from '../../components/ui';
import { api, userName } from '../../services/api';

const inputClassName = 'w-full h-9.5 px-3 rounded-lg border border-line bg-white text-[13.5px] text-ink outline-none transition-shadow focus:border-brand-400 focus:ring-4 focus:ring-brand-100 disabled:bg-gray-50 disabled:text-muted';

const profileFullName = (user: Record<string, unknown> | null): string =>
  typeof user?.full_name === 'string' ? user.full_name : '';

const profilePhone = (user: Record<string, unknown> | null): string =>
  typeof user?.phone === 'string' ? user.phone : '';

export default function ProfileCard({ user, onUserUpdated }: {
  user: Record<string, unknown> | null;
  onUserUpdated: (user: Record<string, unknown>) => void;
}) {
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const [login, setLogin] = useState(userName(user));
  const [fullName, setFullName] = useState(profileFullName(user));
  const [phone, setPhone] = useState(profilePhone(user));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const email = typeof user?.email === 'string' ? user.email : '';

  useEffect(() => {
    if (editing) return;
    setLogin(userName(user));
    setFullName(profileFullName(user));
    setPhone(profilePhone(user));
  }, [user]);

  const cancel = () => {
    setLogin(userName(user));
    setFullName(profileFullName(user));
    setPhone(profilePhone(user));
    setError('');
    setEditing(false);
  };

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const normalizedLogin = login.trim();
    if (!normalizedLogin) {
      setError('Укажите логин');
      return;
    }
    if (saving) return;
    setSaving(true);
    setError('');
    try {
      const updated = await api.updateProfile({ name: normalizedLogin, full_name: fullName.trim(), phone: phone.trim() });
      setLogin(userName(updated));
      setFullName(profileFullName(updated));
      setPhone(profilePhone(updated));
      api.updateUser(updated);
      onUserUpdated(updated);
      setEditing(false);
      toast('ok', 'Профиль сохранён');
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : 'Не удалось сохранить профиль');
    } finally {
      setSaving(false);
    }
  };

  return (
    <section aria-label="Профиль" className="flex flex-wrap items-center gap-4 px-4 py-3.5 rounded-2xl bg-white border border-line">
      <span className="w-12 h-12 rounded-full flex items-center justify-center text-[15px] font-bold text-white shrink-0" style={{ background: 'linear-gradient(135deg, hsl(255 70% 55%), hsl(285 65% 45%))' }}>
        {(login || email).trim().slice(0, 1).toUpperCase() || '?'}
      </span>
      {editing ? (
        <form onSubmit={save} className="min-w-0 flex-1">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <label className="flex flex-col gap-1 text-[11.5px] font-semibold text-muted">Логин
              <input value={login} onChange={event => { setLogin(event.target.value); setError(''); }} maxLength={100} autoComplete="username" autoFocus className={inputClassName} />
            </label>
            <label className="flex flex-col gap-1 text-[11.5px] font-semibold text-muted">Имя
              <input value={fullName} onChange={event => { setFullName(event.target.value); setError(''); }} maxLength={100} autoComplete="name" placeholder="Ваше имя" className={inputClassName} />
            </label>
            <label className="flex flex-col gap-1 text-[11.5px] font-semibold text-muted">E-mail
              <input value={email} disabled autoComplete="email" className={inputClassName} />
            </label>
            <label className="flex flex-col gap-1 text-[11.5px] font-semibold text-muted">Номер телефона
              <input value={phone} onChange={event => { setPhone(event.target.value); setError(''); }} type="tel" maxLength={50} autoComplete="tel" placeholder="+7 999 123-45-67" className={inputClassName} />
            </label>
          </div>
          {error && <div role="alert" className="mt-2 text-[12.5px] font-semibold text-red-500">{error}</div>}
          <div className="mt-3 flex justify-end gap-2">
            <Btn variant="ghost" size="sm" onClick={cancel} disabled={saving}>Отмена</Btn>
            <Btn type="submit" size="sm" disabled={saving}>{saving ? 'Сохраняем…' : 'Сохранить'}</Btn>
          </div>
        </form>
      ) : (
        <>
          <div className="min-w-0 flex-1">
            <div className="text-[15px] font-extrabold text-ink">{login || '—'}</div>
            <div className="text-[13px] text-muted break-all">E-mail: {email || '—'}</div>
            <div className="text-[13px] text-muted mt-0.5">Имя: {fullName || 'не задано'}</div>
            <div className="text-[13px] text-muted mt-0.5">Телефон: {phone || 'не указан'}</div>
          </div>
          <Btn variant="ghost" size="sm" onClick={() => { setError(''); setEditing(true); }}><Pencil size={14} />Изменить</Btn>
        </>
      )}
    </section>
  );
}
