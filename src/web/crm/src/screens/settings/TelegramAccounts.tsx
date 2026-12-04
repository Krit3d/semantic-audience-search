import { ListPlus, Plus, Send, ShieldCheck, Trash2, Upload, X } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Empty, ErrorState, Select, SkeletonLines } from '../../components/kit';
import { Btn, Modal, useToast } from '../../components/ui';
import TelegramMonitoringPanel from './TelegramMonitoring';
import {
  ApiError,
  api,
  type BrandItem,
  type TelegramAccountItem,
  type TelegramAccountPayload,
  type TelegramProxyPool,
} from '../../services/api';

const STATUS_LABELS: Record<TelegramAccountItem['status'], string> = {
  code_request_queued: 'В очереди на запрос кода',
  code_request_in_progress: 'Запрашиваем код через закреплённый прокси',
  awaiting_code: 'Введите код из официального сообщения Telegram',
  awaiting_password: 'Требуется облачный пароль 2FA',
  proxy_error: 'Ошибка закреплённого прокси. Прямое подключение запрещено',
  auth_error: 'Ошибка авторизации. Повторите запрос кода',
  ok: 'Сессия авторизована и сохранена для отправки сообщений',
  error: 'Не удалось авторизовать аккаунт. Повторите запрос',
};

export default function TelegramAccounts({ isAdmin = false }: { isAdmin?: boolean }) {
  const toast = useToast();
  const [accounts, setAccounts] = useState<TelegramAccountItem[]>([]);
  const [brands, setBrands] = useState<BrandItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [addOpen, setAddOpen] = useState(false);
  const [bulkOpen, setBulkOpen] = useState(false);
  const [proxyOpen, setProxyOpen] = useState(false);
  const [deleting, setDeleting] = useState<TelegramAccountItem | null>(null);
  const [deleteSaving, setDeleteSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [accountItems, brandItems] = await Promise.all([api.getTelegramAccounts(), api.getBrands()]);
      setAccounts(accountItems);
      setBrands(brandItems);
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : 'Не удалось загрузить Telegram-аккаунты');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const refreshAccounts = useCallback(async () => {
    try {
      setAccounts(await api.getTelegramAccounts());
    } catch {
      // Keep the last confirmed state during a transient polling failure.
    }
  }, []);

  const hasQueued = accounts.some(item => item.status === 'code_request_queued' || item.status === 'code_request_in_progress');
  useEffect(() => {
    if (!hasQueued) return;
    const timer = window.setInterval(() => void refreshAccounts(), 5000);
    return () => window.clearInterval(timer);
  }, [hasQueued, refreshAccounts]);

  const upsert = useCallback((updated: TelegramAccountItem) => {
    setAccounts(current => current.some(item => item.id === updated.id)
      ? current.map(item => item.id === updated.id ? updated : item)
      : [...current, updated]);
  }, []);

  const upsertMany = useCallback((items: TelegramAccountItem[]) => {
    setAccounts(current => {
      const byId = new Map(current.map(item => [item.id, item]));
      items.forEach(item => byId.set(item.id, item));
      return [...byId.values()].sort((left, right) => left.id - right.id);
    });
  }, []);

  const retry = async (account: TelegramAccountItem) => {
    try {
      const updated = await api.addTelegramAccount({
        phone: account.phone,
        ...(account.brand_id ? { brand_id: account.brand_id } : {}),
      });
      upsert(updated);
    } catch (reason: unknown) {
      toast('err', reason instanceof Error ? reason.message : 'Не удалось повторить авторизацию');
    }
  };

  const removeAccount = async () => {
    if (!deleting || deleteSaving) return;
    const target = deleting;
    setDeleteSaving(true);
    try {
      await api.deleteTelegramAccount(target.id);
      setAccounts(current => current.filter(item => item.id !== target.id));
      setDeleting(null);
      toast('info', `Telegram-аккаунт ${target.login} удалён`);
    } catch (reason: unknown) {
      toast('err', reason instanceof Error ? reason.message : 'Не удалось удалить Telegram-аккаунт');
    } finally {
      setDeleteSaving(false);
    }
  };

  return (
    <div>
      {isAdmin && <TelegramMonitoringPanel />}
      <div className="px-4 pt-4 flex flex-wrap items-center gap-2">
        <span className="w-9 h-9 rounded-[10px] bg-sky-50 text-sky-600 flex items-center justify-center"><Send size={18} /></span>
        <div className="min-w-0">
          <h3 className="m-0 text-[15px] font-extrabold text-ink">Telegram через Telethon</h3>
          <p className="m-0 text-[12px] text-muted">Постоянный прокси · массовая авторизация · автоматический пул отправки</p>
        </div>
        <div className="ml-auto flex flex-wrap gap-2">
          {isAdmin && <Btn size="sm" variant="secondary" className="!rounded-full" onClick={() => setProxyOpen(true)}><Upload size={13} />Прокси</Btn>}
          <Btn size="sm" variant="secondary" className="!rounded-full" onClick={() => setBulkOpen(true)}><ListPlus size={13} />Массовое добавление</Btn>
          <Btn size="sm" className="!rounded-full" onClick={() => setAddOpen(true)}><Plus size={13} />Добавить аккаунт</Btn>
        </div>
      </div>
      <div className="p-4">
        {loading && <SkeletonLines rows={4} />}
        {!loading && error && <ErrorState message={error} onRetry={() => void load()} />}
        {!loading && !error && accounts.length === 0 && (
          <Empty title="Telegram-аккаунтов пока нет" text="Загрузите список номеров или подключите один аккаунт. Прокси будет закреплён автоматически" />
        )}
        {!loading && !error && accounts.length > 0 && (
          <div className="overflow-x-auto rounded-[14px] border border-line">
            <table className="w-full min-w-[820px] border-collapse text-left">
              <thead className="bg-gray-50 text-[11px] uppercase tracking-wide text-muted">
                <tr>
                  <th className="px-3 py-2.5 font-bold">Телефон</th>
                  <th className="px-3 py-2.5 font-bold">Прокси</th>
                  <th className="px-3 py-2.5 font-bold">Состояние</th>
                  <th className="px-3 py-2.5 font-bold">Подтверждение</th>
                  <th className="w-12 px-3 py-2.5"><span className="sr-only">Действия</span></th>
                </tr>
              </thead>
              <tbody>
                {accounts.map(account => (
                  <tr key={account.id} className="border-t border-line align-top">
                    <td className="px-3 py-3">
                      <div className="text-[13.5px] font-extrabold text-ink">{account.username ? `@${account.username}` : account.phone}</div>
                      <div className="text-[11.5px] text-muted">{account.username ? account.phone : brands.find(item => item.id === account.brand_id)?.name || 'Бренд не назначен'}</div>
                    </td>
                    <td className="px-3 py-3 text-[12px] font-semibold">
                      <span className={account.proxy_assigned ? 'text-emerald-700' : 'text-red-700'}>{account.proxy_assigned ? 'Закреплён' : 'Не назначен'}</span>
                    </td>
                    <td className="px-3 py-3 max-w-[250px]">
                      <div className="text-[12px] font-semibold text-body flex items-start gap-1.5">
                        {account.status === 'ok' && <ShieldCheck size={15} className="text-emerald-600 shrink-0 mt-0.5" />}
                        {STATUS_LABELS[account.status]}
                      </div>
                      {account.retry_at && <div className="mt-1 text-[11px] text-amber-700">Повтор после {new Date(account.retry_at).toLocaleTimeString('ru-RU')}</div>}
                    </td>
                    <td className="px-3 py-3 min-w-[230px]">
                      <AccountAuthorization account={account} onSaved={upsert} />
                      {(account.status === 'proxy_error' || account.status === 'auth_error' || account.status === 'error') && (
                        <Btn size="sm" variant="secondary" onClick={() => void retry(account)}>Повторить</Btn>
                      )}
                    </td>
                    <td className="px-3 py-3">
                      <button type="button" aria-label={`Удалить Telegram ${account.login}`} onClick={() => setDeleting(account)} className="w-9 h-9 rounded-lg text-gray-400 hover:bg-red-50 hover:text-red-600 flex items-center justify-center"><Trash2 size={16} /></button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {addOpen && (
        <TelegramAccountForm
          brands={brands}
          onClose={() => setAddOpen(false)}
          onSaved={account => { upsert(account); if (account.status === 'ok') setAddOpen(false); }}
        />
      )}
      {bulkOpen && (
        <BulkAccountsModal
          brands={brands}
          onClose={() => setBulkOpen(false)}
          onSaved={upsertMany}
        />
      )}
      {proxyOpen && <ProxyPoolModal onClose={() => setProxyOpen(false)} />}
      {deleting && (
        <Modal onClose={() => setDeleting(null)} w="max-w-md">
          <div className="px-5 py-4 border-b border-line flex items-center justify-between">
            <h2 className="m-0 text-[16px] font-collab font-semibold text-ink">Удалить Telegram-аккаунт?</h2>
            <button type="button" aria-label="Закрыть" onClick={() => setDeleting(null)} className="text-gray-400 hover:text-gray-600"><X size={18} /></button>
          </div>
          <div className="px-5 py-4 flex flex-col gap-3 text-[13px] leading-relaxed">
            <p className="m-0 font-bold text-ink">Удалить {deleting.username ? `@${deleting.username}` : deleting.phone}?</p>
            {accounts.length === 1 && <div className="px-3 py-2.5 rounded-xl bg-red-50 border border-red-200 text-red-800 font-semibold">Это последний Telegram-аккаунт. После удаления отправка новых Telegram-сообщений будет недоступна.</div>}
            <p className="m-0 text-muted">Будут удалены запись аккаунта и локальные файлы Telethon-сессии. Освобождённый прокси сможет получить другой аккаунт.</p>
          </div>
          <div className="px-5 py-4 border-t border-line flex justify-end gap-2">
            <Btn variant="secondary" size="sm" disabled={deleteSaving} onClick={() => setDeleting(null)}>Отмена</Btn>
            <Btn size="sm" disabled={deleteSaving} onClick={() => void removeAccount()}>{deleteSaving ? 'Удаляем…' : 'Удалить аккаунт'}</Btn>
          </div>
        </Modal>
      )}
    </div>
  );
}

function AccountAuthorization({ account, onSaved }: { account: TelegramAccountItem; onSaved: (account: TelegramAccountItem) => void }) {
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const confirm = async (kind: 'code' | 'password', value: string) => {
    if (saving || !value.trim()) return;
    setSaving(true);
    setError(null);
    try {
      onSaved(await api.confirmTelegramAccount(account.id, kind === 'code' ? { code: value.trim() } : { password: value }));
      setCode('');
      setPassword('');
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : 'Не удалось подтвердить вход');
      setCode('');
      setPassword('');
    } finally {
      setSaving(false);
    }
  };

  if (account.status === 'awaiting_code') {
    return (
      <div className="flex flex-col gap-1.5">
        <div className="flex gap-1.5">
          <input
            aria-label={`Код для ${account.phone}`}
            value={code}
            disabled={saving}
            onChange={event => {
              const value = event.target.value;
              setCode(value);
              const normalized = value.replace(/[\s-]/g, '');
              if (/^\d{5}$/.test(normalized)) void confirm('code', normalized);
            }}
            onKeyDown={event => { if (event.key === 'Enter') void confirm('code', code); }}
            inputMode="numeric"
            autoComplete="one-time-code"
            placeholder="Код из Telegram"
            className="h-9 min-w-0 flex-1 px-3 rounded-lg border border-line text-[13px] outline-none focus:border-brand-400"
          />
          <Btn size="sm" disabled={saving || !code.trim()} onClick={() => void confirm('code', code)}>{saving ? 'Проверяем…' : 'Подтвердить'}</Btn>
        </div>
        {error && <span role="alert" className="text-[11.5px] text-red-600">{error}</span>}
      </div>
    );
  }
  if (account.status === 'awaiting_password') {
    return (
      <div className="flex flex-col gap-1.5">
        <div className="flex gap-1.5">
          <input aria-label={`2FA для ${account.phone}`} type="password" value={password} disabled={saving} onChange={event => setPassword(event.target.value)} autoComplete="current-password" placeholder="Облачный пароль" className="h-9 min-w-0 flex-1 px-3 rounded-lg border border-line text-[13px] outline-none focus:border-brand-400" />
          <Btn size="sm" disabled={saving || !password} onClick={() => void confirm('password', password)}>{saving ? 'Проверяем…' : 'Подтвердить'}</Btn>
        </div>
        {error && <span role="alert" className="text-[11.5px] text-red-600">{error}</span>}
      </div>
    );
  }
  return <span className="text-[12px] text-muted">—</span>;
}

function BulkAccountsModal({ brands, onClose, onSaved }: {
  brands: BrandItem[];
  onClose: () => void;
  onSaved: (accounts: TelegramAccountItem[]) => void;
}) {
  const toast = useToast();
  const [content, setContent] = useState('');
  const [brandId, setBrandId] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [rejected, setRejected] = useState<{ value: string; reason: string }[]>([]);
  const brandOptions = [{ v: '', label: 'Общий пул (без бренда)' }, ...brands.map(item => ({ v: String(item.id), label: item.name }))];

  const submit = async () => {
    if (!content.trim() || saving) return;
    setSaving(true);
    setError(null);
    setRejected([]);
    try {
      const result = await api.bulkAddTelegramAccounts({ content, ...(brandId ? { brand_id: Number(brandId) } : {}) });
      onSaved(result.accounts);
      setRejected(result.rejected);
      toast('info', `Добавлено: ${result.accounts.length}. Свободных прокси: ${result.available_proxies}`);
      if (result.rejected.length === 0) onClose();
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : 'Не удалось загрузить аккаунты');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal onClose={onClose} w="max-w-2xl">
      <div className="px-5 py-4 border-b border-line flex items-center justify-between">
        <h2 className="m-0 text-[16px] font-collab font-semibold text-ink">Массовое добавление Telegram</h2>
        <button type="button" aria-label="Закрыть" onClick={onClose} className="text-gray-400 hover:text-gray-600"><X size={18} /></button>
      </div>
      <div className="px-5 py-4 flex flex-col gap-3">
        <p className="m-0 text-[12.5px] text-muted">По одному номеру на строку или CSV с телефоном в первой колонке. Плюс, пробелы, скобки и дефисы можно не убирать.</p>
        <textarea aria-label="Список номеров" value={content} onChange={event => setContent(event.target.value)} rows={10} placeholder={'+79991234567\n79991234568\n8 (999) 123-45-69'} className="w-full px-3 py-2 rounded-lg border border-line text-[13px] font-mono outline-none focus:border-brand-400" />
        <FileUploadButton label="Выбрать TXT или CSV" onText={setContent} />
        <Select options={brandOptions} value={brandId} onChange={setBrandId} label="Бренд для всех аккаунтов (необязательно)" width="100%" size="md" />
        <p className="m-0 text-[12px] leading-relaxed text-muted">Бренд не обязателен. «Общий пул» позволяет использовать аккаунты для всех брендов. Выбирайте конкретный бренд только для выделенной группы аккаунтов.</p>
        {rejected.length > 0 && <div className="max-h-36 overflow-y-auto rounded-lg bg-red-50 px-3 py-2 text-[12px] text-red-700">{rejected.map((item, index) => <div key={`${item.value}-${index}`}>{item.value}: {item.reason}</div>)}</div>}
        {error && <div role="alert" className="px-3 py-2.5 rounded-xl bg-red-50 border border-red-200 text-red-700 text-[12.5px] font-semibold">{error}</div>}
      </div>
      <div className="px-5 py-4 border-t border-line flex justify-end gap-2">
        <Btn variant="secondary" size="sm" onClick={onClose}>Отмена</Btn>
        <Btn size="sm" disabled={!content.trim() || saving} onClick={() => void submit()}>{saving ? 'Создаём очередь…' : 'Создать очередь'}</Btn>
      </div>
    </Modal>
  );
}

function ProxyPoolModal({ onClose }: { onClose: () => void }) {
  const [content, setContent] = useState('');
  const [pool, setPool] = useState<TelegramProxyPool | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setPool(await api.getTelegramProxyPool());
    } catch (reason: unknown) {
      setMessage(reason instanceof Error ? reason.message : 'Не удалось загрузить пул прокси');
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const submit = async () => {
    if (!content.trim() || saving) return;
    setSaving(true);
    setMessage(null);
    try {
      const result = await api.importTelegramProxies(content);
      setMessage(`Импортировано: ${result.imported}. Дубликаты: ${result.duplicates}. Ошибки: ${result.rejected}`);
      setContent('');
      await load();
    } catch (reason: unknown) {
      setMessage(reason instanceof Error ? reason.message : 'Не удалось импортировать прокси');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal onClose={onClose} w="max-w-2xl">
      <div className="px-5 py-4 border-b border-line flex items-center justify-between">
        <h2 className="m-0 text-[16px] font-collab font-semibold text-ink">Пул прокси Telegram</h2>
        <button type="button" aria-label="Закрыть" onClick={onClose} className="text-gray-400 hover:text-gray-600"><X size={18} /></button>
      </div>
      <div className="px-5 py-4 flex flex-col gap-3">
        {pool && <div className="grid grid-cols-2 md:grid-cols-4 gap-2 text-center text-[12px] font-semibold text-body">{[['Всего', pool.total], ['Свободно', pool.available], ['Закреплено', pool.assigned], ['Отключено', pool.disabled]].map(([label, value]) => <div key={label} className="rounded-lg bg-gray-50 px-2 py-3"><div className="text-[20px] text-ink">{value}</div>{label}</div>)}</div>}
        <p className="m-0 text-[12.5px] text-muted">По одному прокси на строку: URL со схемой или <code>host:port:user:password</code> (без схемы используется SOCKS5). После закрепления прокси не меняется автоматически. Учётные данные шифруются и не отображаются в интерфейсе.</p>
        <textarea aria-label="Список прокси" value={content} onChange={event => setContent(event.target.value)} rows={8} placeholder={'socks5://user:password@host:port\nhost:port:user:password'} className="w-full px-3 py-2 rounded-lg border border-line text-[13px] font-mono outline-none focus:border-brand-400" />
        <FileUploadButton label="Выбрать TXT или CSV" onText={setContent} />
        {message && <div role="status" className="px-3 py-2.5 rounded-xl bg-gray-50 border border-line text-body text-[12.5px] font-semibold">{message}</div>}
      </div>
      <div className="px-5 py-4 border-t border-line flex justify-end gap-2">
        <Btn variant="secondary" size="sm" onClick={onClose}>Закрыть</Btn>
        <Btn size="sm" disabled={!content.trim() || saving} onClick={() => void submit()}>{saving ? 'Импортируем…' : 'Импортировать'}</Btn>
      </div>
    </Modal>
  );
}

function FileUploadButton({ label, onText }: { label: string; onText: (content: string) => void }) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [fileName, setFileName] = useState('');
  const [error, setError] = useState<string | null>(null);

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex flex-wrap items-center gap-2.5 rounded-xl border border-dashed border-brand-300 bg-brand-50/50 px-3 py-3">
        <input
          ref={inputRef}
          aria-label={label}
          type="file"
          accept=".txt,.csv,text/plain,text/csv"
          className="sr-only"
          tabIndex={-1}
          onChange={event => {
            const file = event.target.files?.[0];
            if (!file) return;
            if (file.size > 200_000) {
              setError('Файл слишком большой. Максимум 200 КБ');
              setFileName('');
              event.target.value = '';
              return;
            }
            setError(null);
            setFileName(file.name);
            void file.text().then(onText).catch(() => setError('Не удалось прочитать файл'));
          }}
        />
        <Btn size="sm" variant="secondary" onClick={() => inputRef.current?.click()}><Upload size={14} />{label}</Btn>
        <span className="min-w-0 flex-1 text-[12px] text-muted">{fileName || 'TXT или CSV, до 200 КБ'}</span>
      </div>
      {error && <span role="alert" className="text-[11.5px] text-red-600">{error}</span>}
    </div>
  );
}

const CODE_REQUEST_COOLDOWN_MS = 60_000;

function TelegramAccountForm({ account, brands, onClose, onSaved }: {
  account?: TelegramAccountItem;
  brands: BrandItem[];
  onClose: () => void;
  onSaved: (account: TelegramAccountItem) => void;
}) {
  const [currentAccount, setCurrentAccount] = useState(account);
  const [phone, setPhone] = useState(account?.phone ?? '');
  const [brandId, setBrandId] = useState(String(account?.brand_id ?? ''));
  const [code, setCode] = useState('');
  const [password, setPassword] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [requestAvailableAt, setRequestAvailableAt] = useState<number | null>(null);
  const [requestCooldown, setRequestCooldown] = useState(0);

  useEffect(() => {
    if (requestAvailableAt === null) return;
    const updateCooldown = () => {
      const remaining = Math.max(0, Math.ceil((requestAvailableAt - Date.now()) / 1000));
      setRequestCooldown(remaining);
      if (remaining === 0) setRequestAvailableAt(null);
    };
    updateCooldown();
    const timer = window.setInterval(updateCooldown, 1000);
    return () => window.clearInterval(timer);
  }, [requestAvailableAt]);

  const needsPassword = currentAccount?.status === 'awaiting_password';
  const canRequestCode = Boolean(phone.trim()) && !needsPassword && requestCooldown === 0;
  const valid = Boolean(currentAccount) && Boolean(needsPassword ? password : code.trim());

  const handleSaved = (saved: TelegramAccountItem) => {
    setCurrentAccount(saved);
    setCode('');
    setPassword('');
    onSaved(saved);
  };

  const handleError = (reason: unknown) => {
    setError(reason instanceof Error ? reason.message : 'Не удалось сохранить Telegram-аккаунт');
    if (reason instanceof ApiError) setFieldError(reason.field ?? null);
  };

  const requestCode = async () => {
    if (!canRequestCode || saving) return;
    setSaving(true);
    setError(null);
    setFieldError(null);
    try {
      const saved = await api.addTelegramAccount({
        phone: phone.trim(),
        ...(brandId ? { brand_id: Number(brandId) } : {}),
      } satisfies TelegramAccountPayload);
      handleSaved(saved);
      setRequestAvailableAt(Date.now() + CODE_REQUEST_COOLDOWN_MS);
      setRequestCooldown(CODE_REQUEST_COOLDOWN_MS / 1000);
    } catch (reason: unknown) {
      handleError(reason);
    } finally {
      setSaving(false);
    }
  };

  const submit = async () => {
    if (!currentAccount || !valid || saving) return;
    setSaving(true);
    setError(null);
    setFieldError(null);
    try {
      handleSaved(await api.confirmTelegramAccount(
        currentAccount.id,
        needsPassword ? { password } : { code: code.trim() },
      ));
    } catch (reason: unknown) {
      handleError(reason);
    } finally {
      setSaving(false);
    }
  };

  const brandOptions = [{ v: '', label: 'Без бренда' }, ...brands.map(item => ({ v: String(item.id), label: item.name }))];
  const selectedBrand = brandOptions.find(item => item.v === brandId)?.label ?? 'Без бренда';
  const title = needsPassword
    ? 'Облачный пароль Telegram'
    : currentAccount ? 'Подтверждение Telegram' : 'Добавить Telegram через Telethon';
  const submitLabel = saving
    ? 'Сохраняем…'
    : account ? (needsPassword ? 'Подтвердить пароль' : 'Подтвердить код') : 'Добавить';

  return (
    <Modal onClose={onClose} w="max-w-md">
      <div className="px-5 py-4 border-b border-line flex items-center justify-between">
        <h2 className="m-0 text-[16px] font-collab font-semibold text-ink">{title}</h2>
        <button type="button" aria-label="Закрыть" onClick={onClose} className="text-gray-400 hover:text-gray-600"><X size={18} /></button>
      </div>
      <div className="px-5 py-4 flex flex-col gap-3 overflow-y-auto">
        <p className="m-0 text-[12.5px] leading-relaxed text-muted">
          {needsPassword
            ? 'Telegram запросил облачный пароль двухфакторной аутентификации.'
            : currentAccount
              ? 'Введите код из официального сообщения Telegram. Не передавайте его другим людям.'
              : 'Укажите номер телефона. Прокси будет автоматически закреплён до запроса кода.'}
        </p>
        <label className="flex flex-col gap-1 text-[11.5px] font-semibold text-muted">Номер телефона *
          <input type="tel" value={phone} onChange={event => setPhone(event.target.value)} readOnly={Boolean(currentAccount)} autoFocus={!currentAccount} autoComplete="tel" placeholder="+79991234567" className="h-9 px-3 rounded-lg border border-line text-[13.5px] text-ink outline-none focus:border-brand-400 read-only:bg-gray-50 read-only:text-muted" />
          {fieldError === 'phone' && <span className="text-red-600">{error}</span>}
        </label>
        {!needsPassword && (
          <div className="flex flex-col gap-2">
            <label className="flex flex-col gap-1 text-[11.5px] font-semibold text-muted">Код из Telegram *
              <input value={code} onChange={event => setCode(event.target.value)} disabled={!currentAccount} inputMode="numeric" autoFocus={Boolean(currentAccount)} autoComplete="one-time-code" placeholder={currentAccount ? 'Введите код' : undefined} className="h-9 px-3 rounded-lg border border-line text-[13.5px] text-ink outline-none focus:border-brand-400 disabled:bg-gray-50 disabled:text-muted" />
              {fieldError === 'code' && <span className="text-red-600">{error}</span>}
            </label>
            <Btn size="sm" variant="secondary" className="self-start" disabled={!canRequestCode || saving} onClick={() => void requestCode()}>{saving ? 'Запрашиваем…' : requestCooldown > 0 ? `Запросить код через ${requestCooldown} с` : 'Запросить код'}</Btn>
          </div>
        )}
        {needsPassword && (
          <label className="flex flex-col gap-1 text-[11.5px] font-semibold text-muted">Облачный пароль *
            <input type="password" value={password} onChange={event => setPassword(event.target.value)} autoFocus autoComplete="current-password" className="h-9 px-3 rounded-lg border border-line text-[13.5px] text-ink outline-none focus:border-brand-400" />
            {fieldError === 'password' && <span className="text-red-600">{error}</span>}
          </label>
        )}
        <div className="flex flex-col gap-1 text-[11.5px] font-semibold text-muted">Бренд
          {currentAccount
            ? <div className="h-9 px-3 rounded-lg border border-line bg-gray-50 text-[13.5px] text-muted flex items-center">{selectedBrand}</div>
            : <Select options={brandOptions} value={brandId} onChange={setBrandId} label="Бренд для Telegram" width="100%" size="md" />}
          {fieldError === 'brand_id' && <span className="text-red-600">{error}</span>}
        </div>
        {error && !fieldError && <div role="alert" className="px-3 py-2.5 rounded-xl bg-red-50 border border-red-200 text-red-700 text-[12.5px] font-semibold">{error}</div>}
      </div>
      <div className="px-5 py-4 border-t border-line flex justify-end gap-2">
        <Btn variant="secondary" size="sm" onClick={onClose}>Отмена</Btn>
        <Btn size="sm" disabled={!valid || saving} onClick={() => void submit()}>{submitLabel}</Btn>
      </div>
    </Modal>
  );
}
