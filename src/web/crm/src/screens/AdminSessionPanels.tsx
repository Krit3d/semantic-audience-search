import { useCallback, useEffect, useState } from 'react';
import { ErrorState, SkeletonLines } from '../components/kit';
import { Badge, Btn, Modal, useToast } from '../components/ui';
import {
  api,
  type AdminProxyListResponse,
  type AdminSessionBulkCreateResponse,
  type AdminSessionLocation,
  type AdminTelegramSession,
} from '../services/api';

const LOCATION_LABELS: Record<AdminSessionLocation, string> = {
  pool: 'Общий пул',
  contact: 'Обработка контактов',
  crawler: 'Crawler',
  parser: 'Parser',
};

const PROXY_HEALTH_LABELS: Record<string, string> = {
  online: 'Онлайн',
  offline: 'Нет проверки',
  unknown: 'Не проверялся',
  error: 'Ошибка',
  disabled: 'Отключён',
};

function dateTime(value: string | null): string {
  if (!value) return 'Ещё не было';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? 'Неизвестно' : date.toLocaleString('ru-RU');
}

export function SessionAuthorization({ session, onSaved }: { session: AdminTelegramSession; onSaved: (session: AdminTelegramSession) => void }) {
  const [value, setValue] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  const confirm = async (rawValue?: string) => {
    const candidate = (rawValue ?? value).trim();
    if (saving || !candidate) return;
    setSaving(true);
    setError(null);
    try {
      const result = await api.confirmAdminTelegramSession(
        session.id,
        session.auth_status === 'awaiting_code' ? { code: candidate } : { password: candidate },
      );
      setValue('');
      onSaved(result.session);
      toast('ok', result.session.auth_status === 'ok' ? 'Сессия авторизована. Перезапустите contact-batch' : 'Введите облачный пароль');
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : 'Не удалось подтвердить вход');
      setValue('');
    } finally {
      setSaving(false);
    }
  };

  const retry = async () => {
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      onSaved(await api.requestNewAdminTelegramSessionCode(session.id));
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : 'Не удалось запросить код');
    } finally {
      setSaving(false);
    }
  };

  if (session.auth_status === 'queued' || session.auth_status === 'in_progress') {
    return <div className="text-[11.5px] font-semibold text-sky-700">{session.auth_status === 'queued' ? 'В очереди на запрос кода' : 'Запрашиваем код…'}</div>;
  }
  if (session.auth_status === 'error') {
    return (
      <div className="flex flex-wrap items-center gap-2 text-[11.5px]">
        <span className="font-semibold text-red-700 break-words">{session.last_auth_error ?? 'Ошибка авторизации'}</span>
        <Btn size="xs" variant="secondary" disabled={saving} onClick={() => void retry()}>{saving ? 'Запрашиваем…' : 'Запросить код снова'}</Btn>
        {error && <span role="alert" className="text-red-600">{error}</span>}
      </div>
    );
  }
  if (session.auth_status !== 'awaiting_code' && session.auth_status !== 'awaiting_password') return null;
  const isCode = session.auth_status === 'awaiting_code';
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex flex-wrap gap-1.5">
        <input
          aria-label={`${isCode ? 'Код' : 'Облачный пароль'} для ${session.alias}`}
          type={isCode ? 'text' : 'password'}
          value={value}
          disabled={saving}
          onChange={event => {
            const next = event.target.value;
            setValue(next);
            if (isCode && /^\d{5}$/.test(next.replace(/[\s-]/g, ''))) void confirm(next.replace(/[\s-]/g, ''));
          }}
          onKeyDown={event => { if (event.key === 'Enter') void confirm(); }}
          inputMode={isCode ? 'numeric' : undefined}
          autoComplete={isCode ? 'one-time-code' : 'current-password'}
          placeholder={isCode ? 'Код из Telegram' : 'Облачный пароль 2FA'}
          className="h-8.5 min-w-[180px] flex-1 px-2.5 rounded-lg border border-line text-[12px] outline-none focus:border-brand-400"
        />
        <Btn size="xs" disabled={saving || !value.trim()} onClick={() => void confirm()}>{saving ? 'Проверяем…' : 'Подтвердить'}</Btn>
      </div>
      {error && <span role="alert" className="text-[11px] text-red-600">{error}</span>}
    </div>
  );
}

export function BulkSessionModal({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [phones, setPhones] = useState('');
  const [location, setLocation] = useState<AdminSessionLocation>('contact');
  const [concurrency, setConcurrency] = useState(4);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<AdminSessionBulkCreateResponse | null>(null);
  const [codeText, setCodeText] = useState('');
  const [codeMessage, setCodeMessage] = useState<string | null>(null);

  const submit = async () => {
    if (saving || !phones.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const created = await api.bulkCreateAdminTelegramSessions(phones, location, concurrency);
      setResult(created);
      onSaved();
      toast('ok', `Создано или найдено: ${created.accounts.length}. Ошибки: ${created.rejected.length}. Запрашиваем коды`);
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : 'Не удалось создать сессии');
    } finally {
      setSaving(false);
    }
  };

  useEffect(() => {
    if (!result) return;
    let cancelled = false;
    const refresh = async () => {
      try {
        const current = await api.getAdminTelegramSessions();
        if (cancelled) return;
        setResult(previous => previous ? {
          ...previous,
          accounts: previous.accounts.map(account => current.sessions.find(item => item.id === account.id) ?? account),
        } : previous);
      } catch {
        // Keep the current list during a transient polling failure.
      }
    };
    const timer = window.setInterval(() => void refresh(), 2000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [result !== null]);

  const retryErrors = async () => {
    if (!result || saving) return;
    const failed = result.accounts.filter(item => item.auth_status === 'error');
    if (failed.length === 0) return;
    setSaving(true);
    const responses = await Promise.allSettled(failed.map(item => api.requestNewAdminTelegramSessionCode(item.id)));
    const updated = new Map<number, AdminTelegramSession>();
    responses.forEach((response, index) => {
      if (response.status === 'fulfilled') updated.set(failed[index].id, response.value);
    });
    setResult(previous => previous ? {
      ...previous,
      accounts: previous.accounts.map(account => updated.get(account.id) ?? account),
    } : previous);
    onSaved();
    setSaving(false);
  };

  const applyCodes = async () => {
    if (!result || saving || !codeText.trim()) return;
    setSaving(true);
    setCodeMessage(null);
    let applied = 0;
    let failed = 0;
    const jobs: Array<{ session: AdminTelegramSession; code: string }> = [];
    for (const line of codeText.split(/\r?\n/)) {
      const match = line.match(/(\+?\d{7,15}|\d{4})\D+(\d{5})\b/);
      if (!match) {
        if (line.trim()) failed += 1;
        continue;
      }
      const last4 = match[1].replace(/\D/g, '').slice(-4);
      const matches = result.accounts.filter(item => item.auth_status === 'awaiting_code' && item.phone_mask.replace(/\D/g, '').endsWith(last4));
      if (matches.length === 1) jobs.push({ session: matches[0], code: match[2] });
      else failed += 1;
    }
    for (let index = 0; index < jobs.length; index += 4) {
      const chunk = jobs.slice(index, index + 4);
      const responses = await Promise.allSettled(chunk.map(item => api.confirmAdminTelegramSession(item.session.id, { code: item.code })));
      const updated = new Map<number, AdminTelegramSession>();
      responses.forEach((response, responseIndex) => {
        if (response.status === 'fulfilled') {
          applied += 1;
          updated.set(chunk[responseIndex].session.id, response.value.session);
        } else {
          failed += 1;
        }
      });
      setResult(previous => previous ? {
        ...previous,
        accounts: previous.accounts.map(account => updated.get(account.id) ?? account),
      } : previous);
    }
    if (jobs.length > 0) onSaved();
    setCodeMessage(`Применено кодов: ${applied}. Ошибки или неоднозначные строки: ${failed}`);
    if (failed === 0) setCodeText('');
    setSaving(false);
  };

  const authorized = result?.accounts.filter(item => item.auth_status === 'ok').length ?? 0;
  const awaiting = result?.accounts.filter(item => item.auth_status === 'awaiting_code' || item.auth_status === 'awaiting_password').length ?? 0;
  const failed = result?.accounts.filter(item => item.auth_status === 'error').length ?? 0;
  const queued = result ? Math.max(0, result.accounts.length - authorized - awaiting - failed) : 0;

  return (
    <Modal onClose={onClose} w="max-w-4xl">
      <div className="px-5 py-4 border-b border-line">
        <h2 className="m-0 text-[16px] font-collab font-semibold text-ink">Быстрая массовая авторизация</h2>
        <p className="m-0 mt-1 text-[12px] text-muted">Номера → уникальные прокси → параллельный запрос кодов → подтверждение кода или 2FA</p>
      </div>
      <div className="px-5 py-4 overflow-y-auto flex flex-col gap-3">
        <div className="grid grid-cols-2 gap-3">
          <label className="flex flex-col gap-1 text-[12px] font-semibold text-muted">Назначение
            <select value={location} onChange={event => setLocation(event.target.value as AdminSessionLocation)} className="h-9 px-3 rounded-lg border border-line bg-white text-[13px] text-ink">
              {(['contact', 'crawler', 'parser'] as const).map(value => <option key={value} value={value}>{LOCATION_LABELS[value]}</option>)}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-[12px] font-semibold text-muted">Параллельных запросов: {concurrency}
            <input aria-label="Параллельных запросов" type="number" min={1} max={8} value={concurrency} onChange={event => setConcurrency(Math.max(1, Math.min(8, Number(event.target.value))))} className="h-9 px-3 rounded-lg border border-line text-[13px] text-ink" />
          </label>
        </div>
        <label className="flex flex-col gap-1 text-[12px] font-semibold text-muted">Номера телефонов — по одному на строку
          <textarea aria-label="Список номеров" value={phones} onChange={event => setPhones(event.target.value)} rows={7} placeholder={'+79991234567\n79991234568\n8 (999) 123-45-69'} className="w-full px-3 py-2 rounded-lg border border-line text-[13px] font-mono outline-none focus:border-brand-400" />
        </label>
        {error && <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-3 py-2.5 text-[12.5px] font-semibold text-red-700">{error}</div>}
        {result && (
          <div className="flex flex-col gap-2">
            <div className="grid grid-cols-4 gap-2 text-center text-[11px] font-semibold text-muted">
              {[['Авторизовано', authorized], ['Ждут ввода', awaiting], ['В работе', queued], ['Ошибки', failed]].map(([label, value]) => <div key={label} className="rounded-lg bg-gray-50 px-2 py-2"><div className="text-[18px] font-extrabold text-ink">{value}</div>{label}</div>)}
            </div>
            {failed > 0 && <Btn size="sm" variant="secondary" disabled={saving} onClick={() => void retryErrors()}>Запросить коды для ошибок</Btn>}
            {result.rejected.length > 0 && <div className="max-h-28 overflow-y-auto rounded-lg bg-red-50 px-3 py-2 text-[11.5px] text-red-700">{result.rejected.map((item, index) => <div key={`${item.value}-${index}`}>{item.value}: {item.reason}</div>)}</div>}
            <label className="flex flex-col gap-1 text-[12px] font-semibold text-muted">Массовая вставка кодов — `последние 4 цифры телефона код` или `полный телефон код`
              <textarea aria-label="Массовая вставка кодов" value={codeText} onChange={event => setCodeText(event.target.value)} rows={3} placeholder={'4567 12345\n+79991234567 67890'} className="w-full px-3 py-2 rounded-lg border border-line text-[13px] font-mono outline-none focus:border-brand-400" />
            </label>
            <Btn size="sm" variant="secondary" disabled={!codeText.trim() || saving} onClick={() => void applyCodes()}>Применить коды</Btn>
            {codeMessage && <div role="status" className="rounded-lg bg-gray-50 px-3 py-2 text-[12px] font-semibold text-body">{codeMessage}</div>}
            <div className="max-h-[40vh] overflow-y-auto flex flex-col gap-2">
              {result.accounts.map(session => (
                <div key={session.id} className="rounded-lg border border-line px-3 py-2.5">
                  <div className="mb-1.5 text-[12px] font-bold text-ink">{session.alias} <span className="font-mono font-normal text-muted">{session.phone_mask}</span></div>
                  <SessionAuthorization session={session} onSaved={updated => {
                    setResult(previous => previous ? {
                      ...previous,
                      accounts: previous.accounts.map(account => account.id === updated.id ? updated : account),
                    } : previous);
                    onSaved();
                  }} />
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
      <div className="px-5 py-4 border-t border-line flex justify-end gap-2">
        <Btn variant="secondary" disabled={saving} onClick={onClose}>Закрыть</Btn>
        <Btn disabled={!phones.trim() || saving} onClick={() => void submit()}>{saving ? 'Создаём…' : 'Выделить прокси и запросить коды'}</Btn>
      </div>
    </Modal>
  );
}

export function ProxyPoolModal({ onClose }: { onClose: () => void }) {
  const [data, setData] = useState<AdminProxyListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [content, setContent] = useState('');
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api.getAdminTelegramProxies());
      setError(null);
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : 'Не удалось загрузить прокси');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const importProxies = async () => {
    if (saving || !content.trim()) return;
    setSaving(true);
    setMessage(null);
    try {
      const result = await api.importAdminTelegramProxies(content);
      setMessage(`Импортировано: ${result.imported}. Дубликаты: ${result.duplicates}. Ошибки: ${result.rejected}. Свободно: ${result.available}`);
      setContent('');
      await load();
    } catch (reason: unknown) {
      setMessage(reason instanceof Error ? reason.message : 'Не удалось импортировать прокси');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal onClose={onClose} w="max-w-4xl">
      <div className="px-5 py-4 border-b border-line">
        <h2 className="m-0 text-[16px] font-collab font-semibold text-ink">Прокси общего пула сессий</h2>
        <p className="m-0 mt-1 text-[12px] text-muted">Назначение «один прокси → одна сессия → один процесс». Секреты не отображаются</p>
      </div>
      <div className="px-5 py-4 overflow-y-auto flex flex-col gap-3">
        {loading && !data && <SkeletonLines rows={5} />}
        {error && !data && <ErrorState message={error} onRetry={() => void load()} />}
        {data && (
          <>
            <div className="grid grid-cols-2 md:grid-cols-5 gap-2 text-center text-[11px] font-semibold text-muted">
              {[['Всего', data.summary.total], ['Свободно', data.summary.available], ['Назначено', data.summary.assigned], ['Отключено', data.summary.disabled], ['Онлайн', data.summary.online]].map(([label, value]) => <div key={label} className="rounded-lg bg-gray-50 px-2 py-2.5"><div className="text-[18px] font-extrabold text-ink">{value}</div>{label}</div>)}
            </div>
            <div className="max-h-[40vh] overflow-y-auto flex flex-col gap-1.5">
              {data.proxies.map(proxy => (
                <div key={proxy.id} className="rounded-lg border border-line px-3 py-2.5 flex flex-wrap items-center gap-2 text-[12px]">
                  <span className="font-mono font-bold text-ink">{proxy.display}</span>
                  <Badge tone={proxy.health === 'online' ? 'green' : proxy.health === 'error' || proxy.health === 'disabled' ? 'red' : 'gray'}>{PROXY_HEALTH_LABELS[proxy.health]}</Badge>
                  <span className="text-muted">{proxy.assigned_alias ? `${proxy.assigned_alias} · ${proxy.assigned_location ? LOCATION_LABELS[proxy.assigned_location] : ''}` : 'Свободен'}</span>
                  <span className="ml-auto text-[11px] text-muted">{dateTime(proxy.last_check_at)}</span>
                  {proxy.last_error_code && <span className="w-full text-[11px] text-red-600">{proxy.last_error_code}</span>}
                </div>
              ))}
            </div>
          </>
        )}
        <label className="flex flex-col gap-1 text-[12px] font-semibold text-muted">Импорт прокси
          <textarea aria-label="Список прокси" value={content} onChange={event => setContent(event.target.value)} rows={5} placeholder={'host:port:user:password\nhttp://user:password@host:port'} className="w-full px-3 py-2 rounded-lg border border-line text-[13px] font-mono outline-none focus:border-brand-400" />
        </label>
        {message && <div role="status" className="rounded-lg bg-gray-50 px-3 py-2 text-[12px] font-semibold text-body">{message}</div>}
      </div>
      <div className="px-5 py-4 border-t border-line flex justify-end gap-2">
        <Btn variant="secondary" onClick={onClose}>Закрыть</Btn>
        <Btn disabled={!content.trim() || saving} onClick={() => void importProxies()}>{saving ? 'Импортируем…' : 'Импортировать'}</Btn>
      </div>
    </Modal>
  );
}
