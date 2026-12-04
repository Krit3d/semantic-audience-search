import { Database, FolderInput, Network, RefreshCw, Upload, Users } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { Empty, ErrorState, SkeletonLines } from '../components/kit';
import { Badge, Btn, Modal, useToast } from '../components/ui';
import { BulkSessionModal, ProxyPoolModal, SessionAuthorization } from './AdminSessionPanels';
import {
  api,
  type AdminSessionImportResponse,
  type AdminSessionListResponse,
  type AdminSessionLocation,
  type AdminTelegramSession,
} from '../services/api';

const LOCATION_LABELS: Record<AdminSessionLocation, string> = {
  pool: 'Общий пул',
  contact: 'Обработка контактов',
  crawler: 'Crawler',
  parser: 'Parser',
};

const HEALTH_LABELS: Record<AdminTelegramSession['health'], string> = {
  online: 'Онлайн',
  offline: 'Нет связи',
  unknown: 'Нет heartbeat',
  paused: 'Приостановлена',
  error: 'Ошибка',
};

const HEALTH_TONES: Record<AdminTelegramSession['health'], string> = {
  online: 'green',
  offline: 'amber',
  unknown: 'gray',
  paused: 'gray',
  error: 'red',
};

function dateTime(value: string | null): string {
  if (!value) return 'Ещё не было';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? 'Неизвестно' : date.toLocaleString('ru-RU');
}

export default function SessionPoolScreen() {
  const toast = useToast();
  const [data, setData] = useState<AdminSessionListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [bulkOpen, setBulkOpen] = useState(false);
  const [proxyOpen, setProxyOpen] = useState(false);
  const [moving, setMoving] = useState<AdminTelegramSession | null>(null);
  const [destinations, setDestinations] = useState<Record<number, AdminSessionLocation>>({});
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async (background = false) => {
    if (background) setRefreshing(true);
    else setLoading(true);
    try {
      setData(await api.getAdminTelegramSessions());
      setError(null);
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : 'Не удалось загрузить пул сессий');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(true), 30_000);
    return () => window.clearInterval(timer);
  }, [load]);

  const updateSession = useCallback((updated: AdminTelegramSession) => {
    setData(current => current ? {
      ...current,
      sessions: current.sessions.map(item => item.id === updated.id ? updated : item),
    } : current);
  }, []);

  const registerExisting = async () => {
    if (busy) return;
    setBusy('register');
    try {
      const result: AdminSessionImportResponse = await api.registerAdminTelegramSessions();
      toast('ok', `Добавлено: ${result.imported}. Уже в пуле: ${result.duplicates}. Ошибки чтения: ${result.rejected}`);
      await load(true);
    } catch (reason: unknown) {
      toast('err', reason instanceof Error ? reason.message : 'Не удалось зарегистрировать сессии');
    } finally {
      setBusy(null);
    }
  };

  const toggleEnabled = async (session: AdminTelegramSession) => {
    if (busy) return;
    setBusy(`enabled-${session.id}`);
    try {
      const result = await api.setAdminTelegramSessionEnabled(session.id, !session.enabled);
      updateSession(result.session);
      toast('ok', result.session.enabled ? 'Работа разрешена. Запустите нужный процесс' : 'Сессия приостановлена. Остановите её процесс перед переносом');
    } catch (reason: unknown) {
      toast('err', reason instanceof Error ? reason.message : 'Не удалось изменить состояние');
    } finally {
      setBusy(null);
    }
  };

  const assignProxy = async (session: AdminTelegramSession) => {
    if (busy) return;
    setBusy(`proxy-${session.id}`);
    try {
      const result = await api.assignAdminTelegramProxies([session.id]);
      if (result.sessions[0]) updateSession(result.sessions[0]);
      const rejection = result.rejected[0];
      if (rejection) toast('err', rejection.reason);
      else toast('ok', 'Прокси закреплён за сессией. Перезапустите процесс');
    } catch (reason: unknown) {
      toast('err', reason instanceof Error ? reason.message : 'Не удалось назначить прокси');
    } finally {
      setBusy(null);
    }
  };

  const move = async () => {
    if (!moving || busy) return;
    const target = moving;
    const destination = destinations[target.id] ?? (target.location === 'pool' ? 'contact' : 'pool');
    setBusy(`move-${target.id}`);
    try {
      const result = await api.moveAdminTelegramSession(target.id, destination);
      updateSession(result.session);
      setMoving(null);
      toast('ok', `Файлы перенесены в «${LOCATION_LABELS[destination]}». Требуется перезапуск процесса`);
    } catch (reason: unknown) {
      toast('err', reason instanceof Error ? reason.message : 'Не удалось перенести сессию');
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="h-full overflow-y-auto scroll-thin bg-page">
      <div className="max-w-[1500px] px-6 py-6 flex flex-col gap-5">
        <div className="flex flex-wrap items-start gap-3">
          <span className="w-11 h-11 rounded-[12px] bg-brand-50 text-brand-600 flex items-center justify-center"><Database size={22} /></span>
          <div>
            <h1 className="m-0 text-[22px] font-collab font-semibold text-ink">Общий пул Telegram-сессий</h1>
            <p className="m-0 mt-1 text-[12.5px] text-muted">Отдельная система для contact, crawler и parser. Только администраторы, ручное управление файлами на german</p>
          </div>
          <div className="ml-auto flex flex-wrap gap-2">
            <Btn variant="secondary" disabled={refreshing} onClick={() => void load(true)}><RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />Обновить</Btn>
            <Btn variant="secondary" disabled={busy !== null} onClick={() => void registerExisting()}><FolderInput size={14} />{busy === 'register' ? 'Сканируем…' : 'Зарегистрировать существующие'}</Btn>
            <Btn variant="secondary" onClick={() => setProxyOpen(true)}><Network size={14} />Прокси</Btn>
            <Btn variant="secondary" onClick={() => setBulkOpen(true)}><Users size={14} />Массовая авторизация</Btn>
            <Btn onClick={() => setUploadOpen(true)}><Upload size={14} />Загрузить сессию</Btn>
          </div>
        </div>

        <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-[12.5px] leading-relaxed text-amber-900">
          Перед переносом сначала приостановите сессию и остановите её процесс. Перенос не перезаписывает файлы и не запускает workers автоматически. Телефоны и секреты прокси полностью не показываются.
        </div>

        {loading && !data && <div className="rounded-xl border border-line bg-white p-5"><SkeletonLines rows={7} /></div>}
        {error && !data && <ErrorState message={error} onRetry={() => void load()} />}
        {data && (
          <>
            {error && <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-[12.5px] font-semibold text-red-700">{error}. Показаны последние успешно загруженные данные.</div>}
            <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-7 gap-2">
              {[
                ['Всего', data.summary.total],
                ['Онлайн', data.summary.online],
                ['Доступно', data.summary.available],
                ['Назначено', data.summary.assigned],
                ['Приостановлено', data.summary.paused],
                ['Ошибки', data.summary.errors],
                ['Нужен перезапуск', data.summary.restart_required],
              ].map(([label, value]) => (
                <div key={label} className="rounded-xl border border-line bg-white px-3 py-3">
                  <div className="text-[20px] font-extrabold text-ink tabular-nums">{value}</div>
                  <div className="mt-0.5 text-[11px] font-semibold text-muted">{label}</div>
                </div>
              ))}
            </div>

            {data.sessions.length === 0 ? (
              <div className="rounded-xl border border-line bg-white p-4">
                <Empty title="Пул пока пуст" text="Зарегистрируйте сессии, уже находящиеся на german, или загрузите новую пару .session и .json" />
              </div>
            ) : (
              <div className="grid grid-cols-1 2xl:grid-cols-2 gap-3">
                {data.sessions.map(session => {
                  const destination = destinations[session.id] ?? (session.location === 'pool' ? 'contact' : 'pool');
                  return (
                    <article key={session.id} className="rounded-xl border border-line bg-white p-4 flex flex-col gap-3">
                      <div className="flex flex-wrap items-start gap-2">
                        <div className="min-w-0">
                          <h2 className="m-0 text-[15px] font-extrabold text-ink break-words">{session.alias}</h2>
                          <div className="mt-0.5 text-[12px] font-mono text-muted">{session.phone_mask}</div>
                        </div>
                        <div className="ml-auto flex flex-wrap justify-end gap-1.5">
                          <Badge tone={HEALTH_TONES[session.health]} dot>{HEALTH_LABELS[session.health]}</Badge>
                          {session.restart_required && <Badge tone="amber">Нужен перезапуск</Badge>}
                        </div>
                      </div>

                      <dl className="grid grid-cols-2 md:grid-cols-4 gap-x-3 gap-y-2 text-[12px]">
                        <div><dt className="text-muted">Назначение</dt><dd className="mt-0.5 font-semibold text-body">{LOCATION_LABELS[session.location]}</dd></div>
                        <div><dt className="text-muted">Прокси</dt><dd className="mt-0.5 font-semibold text-body break-words">{session.proxy_display ?? 'Не указан'}</dd></div>
                        <div><dt className="text-muted">Heartbeat</dt><dd className="mt-0.5 font-semibold text-body">{dateTime(session.last_heartbeat_at)}</dd></div>
                        <div><dt className="text-muted">Обработано / проверено</dt><dd className="mt-0.5 font-semibold text-body tabular-nums">{session.processed_total} / {session.validations_total}</dd></div>
                      </dl>

                      {session.last_error_code && <div className="rounded-lg bg-red-50 px-3 py-2 text-[11.5px] font-semibold text-red-700 break-words">Ошибка: {session.last_error_code}</div>}
                      {session.auth_status !== 'ok' && <SessionAuthorization session={session} onSaved={updateSession} />}

                      <div className="mt-auto flex flex-wrap items-end gap-2 border-t border-slate-100 pt-3">
                        {!session.proxy_display && <Btn size="sm" variant="secondary" disabled={busy !== null} onClick={() => void assignProxy(session)}>Выделить прокси</Btn>}
                        <Btn size="sm" variant={session.enabled ? 'danger' : 'secondary'} disabled={busy !== null} onClick={() => void toggleEnabled(session)}>
                          {busy === `enabled-${session.id}` ? 'Сохраняем…' : session.enabled ? 'Приостановить' : 'Разрешить работу'}
                        </Btn>
                        <label className="flex items-center gap-1.5 text-[11.5px] font-semibold text-muted">
                          <span>В</span>
                          <select
                            aria-label={`Назначение для ${session.alias}`}
                            value={destination}
                            onChange={event => setDestinations(current => ({ ...current, [session.id]: event.target.value as AdminSessionLocation }))}
                            className="h-8.5 max-w-[180px] rounded-lg border border-line bg-white px-2 text-[12px] font-semibold text-body"
                          >
                            {Object.entries(LOCATION_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                          </select>
                        </label>
                        <Btn
                          size="sm"
                          variant="secondary"
                          disabled={busy !== null || session.enabled || destination === session.location}
                          onClick={() => setMoving(session)}
                        >
                          Перенести
                        </Btn>
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </>
        )}
      </div>

      {proxyOpen && <ProxyPoolModal onClose={() => setProxyOpen(false)} />}
      {bulkOpen && <BulkSessionModal onClose={() => setBulkOpen(false)} onSaved={() => void load(true)} />}

      {uploadOpen && (
        <UploadSessionModal
          busy={busy === 'upload'}
          onClose={() => { if (busy !== 'upload') setUploadOpen(false); }}
          onStarted={() => setBusy('upload')}
          onFinished={() => setBusy(null)}
          onSaved={session => {
            setData(current => current ? { ...current, sessions: [...current.sessions.filter(item => item.id !== session.id), session] } : current);
            setUploadOpen(false);
            void load(true);
          }}
        />
      )}

      {moving && (
        <Modal onClose={() => { if (!busy) setMoving(null); }} w="max-w-md">
          <div className="px-5 py-4 border-b border-line">
            <h2 className="m-0 text-[16px] font-collab font-semibold text-ink">Перенести {moving.alias}?</h2>
          </div>
          <div className="px-5 py-4 text-[13px] leading-relaxed text-body">
            Назначение: <b>{LOCATION_LABELS[destinations[moving.id] ?? (moving.location === 'pool' ? 'contact' : 'pool')]}</b>.
            Файл не будет перезаписан. Убедитесь, что процесс этой сессии остановлен.
          </div>
          <div className="px-5 py-4 border-t border-line flex justify-end gap-2">
            <Btn variant="secondary" disabled={busy !== null} onClick={() => setMoving(null)}>Отмена</Btn>
            <Btn disabled={busy !== null} onClick={() => void move()}>{busy ? 'Переносим…' : 'Подтвердить перенос'}</Btn>
          </div>
        </Modal>
      )}
    </div>
  );
}

function UploadSessionModal({ busy, onClose, onStarted, onFinished, onSaved }: {
  busy: boolean;
  onClose: () => void;
  onStarted: () => void;
  onFinished: () => void;
  onSaved: (session: AdminTelegramSession) => void;
}) {
  const toast = useToast();
  const [alias, setAlias] = useState('');
  const [phone, setPhone] = useState('');
  const [location, setLocation] = useState<AdminSessionLocation>('pool');
  const [proxyUrl, setProxyUrl] = useState('');
  const [sessionFile, setSessionFile] = useState<File | null>(null);
  const [configFile, setConfigFile] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    if (busy || !sessionFile || !configFile) return;
    onStarted();
    setError(null);
    try {
      const result = await api.uploadAdminTelegramSession({
        alias: alias.trim(),
        phone: phone.trim(),
        location,
        proxy_url: proxyUrl.trim(),
        session_file: sessionFile,
        config_file: configFile,
      });
      toast('ok', result.duplicate ? 'Такая сессия уже есть в пуле' : 'Сессия загружена и зарегистрирована');
      onSaved(result.session);
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : 'Не удалось загрузить сессию');
    } finally {
      onFinished();
    }
  };

  const valid = alias.trim().length > 0 && phone.trim().length >= 8 && proxyUrl.trim().length > 0 && sessionFile && configFile;

  return (
    <Modal onClose={onClose} w="max-w-xl">
      <div className="px-5 py-4 border-b border-line">
        <h2 className="m-0 text-[16px] font-collab font-semibold text-ink">Загрузить Telegram-сессию</h2>
        <p className="m-0 mt-1 text-[12px] text-muted">Файлы отправляются напрямую на german. Полный телефон в списке не отображается</p>
      </div>
      <div className="px-5 py-4 overflow-y-auto flex flex-col gap-3 text-[12.5px]">
        <label className="flex flex-col gap-1 font-semibold text-muted">Понятное имя *
          <input value={alias} onChange={event => setAlias(event.target.value)} maxLength={100} placeholder="Contact 031" className="h-9 px-3 rounded-lg border border-line text-[13px] text-ink outline-none focus:border-brand-400" />
        </label>
        <label className="flex flex-col gap-1 font-semibold text-muted">Телефон *
          <input value={phone} onChange={event => setPhone(event.target.value)} placeholder="+79991234567" autoComplete="off" className="h-9 px-3 rounded-lg border border-line text-[13px] text-ink outline-none focus:border-brand-400" />
        </label>
        <label className="flex flex-col gap-1 font-semibold text-muted">Назначение
          <select value={location} onChange={event => setLocation(event.target.value as AdminSessionLocation)} className="h-9 px-3 rounded-lg border border-line bg-white text-[13px] text-ink">
            {Object.entries(LOCATION_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label className="flex flex-col gap-1 font-semibold text-muted">Proxy URL *
          <input value={proxyUrl} onChange={event => setProxyUrl(event.target.value)} placeholder="http://user:password@host:port" autoComplete="off" className="h-9 px-3 rounded-lg border border-line text-[13px] text-ink outline-none focus:border-brand-400" />
        </label>
        <label className="flex flex-col gap-1 font-semibold text-muted">Файл .session *
          <input type="file" accept=".session" onChange={event => setSessionFile(event.target.files?.[0] ?? null)} className="text-[12px] text-body" />
          <span className="font-normal">SQLite Telethon, до 10 МБ</span>
        </label>
        <label className="flex flex-col gap-1 font-semibold text-muted">JSON-конфиг *
          <input type="file" accept=".json,application/json" onChange={event => setConfigFile(event.target.files?.[0] ?? null)} className="text-[12px] text-body" />
          <span className="font-normal">С api_id и api_hash, до 1 МБ</span>
        </label>
        {error && <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-3 py-2.5 font-semibold text-red-700">{error}</div>}
      </div>
      <div className="px-5 py-4 border-t border-line flex justify-end gap-2">
        <Btn variant="secondary" disabled={busy} onClick={onClose}>Отмена</Btn>
        <Btn disabled={!valid || busy} onClick={() => void submit()}>{busy ? 'Загружаем…' : 'Загрузить и зарегистрировать'}</Btn>
      </div>
    </Modal>
  );
}
