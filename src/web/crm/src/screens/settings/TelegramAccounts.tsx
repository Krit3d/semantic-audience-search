import { Plus, Send, ShieldCheck, Trash2, X } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { Empty, ErrorState, Select, SkeletonLines } from '../../components/kit';
import { Btn, Modal, useToast } from '../../components/ui';
import {
  ApiError,
  api,
  type BrandItem,
  type TelegramAccountItem,
  type TelegramAccountPayload,
} from '../../services/api';

const STATUS_LABELS: Record<TelegramAccountItem['status'], string> = {
  awaiting_code: 'Введите код из сообщения Telegram, чтобы завершить вход',
  awaiting_password: 'На аккаунте включена 2FA. Введите облачный пароль Telegram',
  ok: 'Сессия авторизована и сохранена для отправки сообщений',
  error: 'Не удалось авторизовать аккаунт. Добавьте его повторно',
};

export default function TelegramAccounts() {
  const toast = useToast();
  const [accounts, setAccounts] = useState<TelegramAccountItem[]>([]);
  const [brands, setBrands] = useState<BrandItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [addOpen, setAddOpen] = useState(false);
  const [confirming, setConfirming] = useState<TelegramAccountItem | null>(null);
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

  const upsert = (updated: TelegramAccountItem) => {
    setAccounts(current => current.some(item => item.id === updated.id)
      ? current.map(item => item.id === updated.id ? updated : item)
      : [...current, updated]);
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
      <div className="px-4 pt-4 flex flex-wrap items-center gap-2">
        <span className="w-9 h-9 rounded-[10px] bg-sky-50 text-sky-600 flex items-center justify-center"><Send size={18} /></span>
        <div className="min-w-0">
          <h3 className="m-0 text-[15px] font-extrabold text-ink">Telegram через Telethon</h3>
          <p className="m-0 text-[12px] text-muted">Постоянные сессии · отправка сообщений в любой момент</p>
        </div>
        <Btn size="sm" className="ml-auto !rounded-full" onClick={() => setAddOpen(true)}><Plus size={13} />Добавить аккаунт</Btn>
      </div>
      <div className="p-4">
        {loading && <SkeletonLines rows={4} />}
        {!loading && error && <ErrorState message={error} onRetry={() => void load()} />}
        {!loading && !error && accounts.length === 0 && (
          <Empty title="Telegram-аккаунтов пока нет" text="Подключите аккаунт по номеру телефона и подтвердите вход кодом из Telegram" />
        )}
        {!loading && !error && accounts.length > 0 && (
          <div className="flex flex-col gap-3">
            {accounts.map(account => (
              <article key={account.id} className="p-3.5 rounded-[14px] border border-line bg-white flex flex-col gap-3">
                <div className="flex items-start gap-3">
                  <span className="w-10 h-10 rounded-full bg-sky-50 text-sky-600 flex items-center justify-center shrink-0"><Send size={18} /></span>
                  <div className="min-w-0 flex-1">
                    <div className="text-[14px] font-extrabold text-ink">{account.username ? `@${account.username}` : account.phone}</div>
                    <div className="text-[12px] text-muted">
                      {account.username ? `${account.phone} · ` : ''}
                      {brands.find(item => item.id === account.brand_id)?.name
                        ? `Бренд: ${brands.find(item => item.id === account.brand_id)?.name}`
                        : 'Бренд не назначен'}
                    </div>
                  </div>
                  <button type="button" aria-label={`Удалить Telegram ${account.login}`} onClick={() => setDeleting(account)} className="w-9 h-9 rounded-lg text-gray-400 hover:bg-red-50 hover:text-red-600 flex items-center justify-center"><Trash2 size={16} /></button>
                </div>
                <div className="flex flex-wrap gap-1.5 text-[11.5px] font-semibold">
                  <span className="px-2 py-0.5 rounded-md bg-sky-50 text-sky-700">telegram · telethon</span>
                  <span className="px-2 py-0.5 rounded-md bg-gray-100 text-gray-700">{account.rotation_enabled ? 'доступен для отправки' : 'требуется подтверждение'}</span>
                </div>
                <div className="text-[13px] font-semibold text-body flex items-start gap-2">
                  {account.status === 'ok' && <ShieldCheck size={16} className="text-emerald-600 shrink-0 mt-0.5" />}
                  {STATUS_LABELS[account.status]}
                </div>
                {account.status === 'awaiting_code' && <Btn size="sm" variant="secondary" onClick={() => setConfirming(account)}>Ввести код</Btn>}
                {account.status === 'awaiting_password' && <Btn size="sm" variant="secondary" onClick={() => setConfirming(account)}>Ввести облачный пароль</Btn>}
              </article>
            ))}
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
      {confirming && (
        <TelegramAccountForm
          account={confirming}
          brands={brands}
          onClose={() => setConfirming(null)}
          onSaved={account => { upsert(account); if (account.status === 'ok') setConfirming(null); }}
        />
      )}
      {deleting && (
        <Modal onClose={() => setDeleting(null)} w="max-w-md">
          <div className="px-5 py-4 border-b border-line flex items-center justify-between">
            <h2 className="m-0 text-[16px] font-collab font-semibold text-ink">Удалить Telegram-аккаунт?</h2>
            <button type="button" aria-label="Закрыть" onClick={() => setDeleting(null)} className="text-gray-400 hover:text-gray-600"><X size={18} /></button>
          </div>
          <div className="px-5 py-4 flex flex-col gap-3 text-[13px] leading-relaxed">
            <p className="m-0 font-bold text-ink">Удалить {deleting.username ? `@${deleting.username}` : deleting.phone}?</p>
            {accounts.length === 1 && <div className="px-3 py-2.5 rounded-xl bg-red-50 border border-red-200 text-red-800 font-semibold">Это последний Telegram-аккаунт. После удаления отправка новых Telegram-сообщений будет недоступна.</div>}
            <p className="m-0 text-muted">Будут удалены запись аккаунта и локальные файлы Telethon-сессии. Диалоги, сделки и история сообщений останутся.</p>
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
              : 'Укажите номер телефона. Telegram пришлёт код входа в приложение.'}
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
