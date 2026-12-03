import { Activity, HelpCircle, RefreshCw } from 'lucide-react';
import { useCallback, useEffect, useId, useRef, useState, type CSSProperties } from 'react';
import { Empty, ErrorState, SkeletonLines } from '../../components/kit';
import { Btn } from '../../components/ui';
import { api, type TelegramMonitoring } from '../../services/api';

const REFRESH_INTERVAL_MS = 30_000;

const ACCOUNT_STATUS_LABELS: Record<string, string> = {
  ok: 'Сессия авторизована',
  code_request_queued: 'Ожидает запроса кода',
  code_request_in_progress: 'Запрашивается код',
  awaiting_code: 'Нужен код из Telegram',
  awaiting_password: 'Нужен облачный пароль 2FA',
  proxy_error: 'Ошибка прокси',
  auth_error: 'Ошибка авторизации',
  error: 'Неизвестная ошибка',
};

function dateTime(value: string | null): string {
  if (!value) return 'Проверки ещё не было';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? 'Нет данных' : date.toLocaleString('ru-RU');
}

function HelpTip({ label, text, downward = false }: { label: string; text: string; downward?: boolean }) {
  const id = useId();
  const buttonRef = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState<CSSProperties>({});

  const show = () => {
    const rect = buttonRef.current?.getBoundingClientRect();
    if (!rect) return;
    const width = Math.min(256, window.innerWidth - 16);
    const center = rect.left + rect.width / 2;
    const left = Math.max(8, Math.min(center - width / 2, window.innerWidth - width - 8));
    const below = downward || rect.top < 220;
    setPosition({
      left,
      width,
      ...(below
        ? { top: rect.bottom + 7 }
        : { bottom: window.innerHeight - rect.top + 7 }),
    });
    setOpen(true);
  };

  return (
    <span className="inline-flex shrink-0">
      <button
        ref={buttonRef}
        type="button"
        aria-label={`Подсказка: ${label}`}
        aria-describedby={id}
        aria-expanded={open}
        onMouseEnter={show}
        onMouseLeave={() => setOpen(false)}
        onFocus={show}
        onBlur={() => setOpen(false)}
        onClick={() => { if (open) setOpen(false); else show(); }}
        className="inline-flex w-5 h-5 items-center justify-center rounded-full text-gray-400 hover:text-brand-600 hover:bg-brand-50 focus:outline-none focus:ring-2 focus:ring-brand-200"
      >
        <HelpCircle size={13} aria-hidden="true" />
      </button>
      <span
        role="tooltip"
        id={id}
        style={position}
        className={'fixed z-[80] rounded-lg bg-gray-900 px-3 py-2 text-[11px] font-medium leading-relaxed normal-case tracking-normal text-white shadow-xl ' + (open ? 'block' : 'hidden')}
      >
        {text}
      </span>
    </span>
  );
}

function MetricValues({ values, label }: { values: [number, number, number]; label: string }) {
  const periods = ['60 мин', 'Сегодня', 'Всего'];
  return (
    <div role="group" className="flex flex-wrap gap-x-2.5 gap-y-1 tabular-nums" aria-label={`${label}: за 60 минут ${values[0]}, сегодня ${values[1]}, всего ${values[2]}`}>
      {periods.map((period, index) => (
        <span key={period} className="whitespace-nowrap">
          <span className="text-[10.5px] font-medium text-muted">{period}: </span>
          <b className="text-ink">{values[index]}</b>
        </span>
      ))}
    </div>
  );
}

function ColumnTitle({ label, text }: { label: string; text: string }) {
  return (
    <div className="flex items-center gap-1">
      <span>{label}</span>
      <HelpTip label={label} text={text} downward />
    </div>
  );
}

export default function TelegramMonitoringPanel() {
  const [data, setData] = useState<TelegramMonitoring | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (background = false) => {
    if (background) setRefreshing(true);
    else setLoading(true);
    try {
      const result = await api.getTelegramMonitoring();
      setData(result);
      setError(null);
    } catch (reason: unknown) {
      setError(reason instanceof Error ? reason.message : 'Не удалось загрузить мониторинг');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(true), REFRESH_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  return (
    <section aria-labelledby="telegram-monitoring-title" className="mx-4 mt-4 rounded-[14px] border border-line bg-page">
      <div className="px-4 py-3.5 bg-white border-b border-line flex flex-wrap items-center gap-3 rounded-t-[13px]">
        <span className="w-9 h-9 rounded-[10px] bg-emerald-50 text-emerald-600 flex items-center justify-center"><Activity size={18} /></span>
        <div className="min-w-0">
          <h4 id="telegram-monitoring-title" className="m-0 text-[14px] font-extrabold text-ink">Мониторинг Telegram</h4>
          <p className="m-0 text-[11.5px] text-muted">Только администраторы · период «сегодня» по UTC · обновление каждые 30 секунд</p>
        </div>
        <Btn size="sm" variant="secondary" className="ml-auto !rounded-full" disabled={refreshing} onClick={() => void load(true)}>
          <RefreshCw size={13} className={refreshing ? 'animate-spin' : ''} />Обновить
        </Btn>
      </div>

      {loading && !data && <div className="p-4 bg-white"><SkeletonLines rows={5} /></div>}
      {error && !data && <div className="p-4 bg-white"><ErrorState message={error} onRetry={() => void load()} /></div>}
      {data && (
        <>
          {error && <div role="alert" className="px-4 py-2 bg-red-50 border-b border-red-200 text-[12px] font-semibold text-red-700">{error}. Показаны данные последнего успешного запроса.</div>}

          <div className="px-3 pt-3 text-[10.5px] font-bold uppercase tracking-wide text-muted">Состояние аккаунтов</div>
          <div className="p-3 grid grid-cols-2 md:grid-cols-4 gap-2">
            {[
              ['Всего аккаунтов', data.totals.accounts_total, 'Активные записи Telegram в этом профиле, включая ожидающие авторизации. Удалённые аккаунты не учитываются.'],
              ['Работают сейчас', data.totals.working, `Аккаунты, которые авторизованы, включены в ротацию, имеют активный прокси и прошли проверку связи не более ${data.health_stale_after_seconds} секунд назад. Только они доступны воркеру для отправки.`],
              ['Авторизованы', data.totals.authorized, 'Аккаунты с успешно сохранённой Telegram-сессией и закреплённым прокси. Могут временно не работать из-за связи, отключённой ротации или прокси.'],
              ['Не работают', data.totals.needs_attention, 'Всего минус работающие. Сюда входят как ошибки, так и аккаунты в очереди на код или ожидающие 2FA. Откройте строку аккаунта, чтобы увидеть причину.'],
            ].map(([label, value, text]) => (
              <div key={label} className="rounded-xl border border-line bg-white px-3 py-2.5">
                <div className="text-[20px] leading-6 font-extrabold text-ink tabular-nums">{value}</div>
                <div className="mt-0.5 flex items-center gap-1 text-[11px] font-semibold text-muted">
                  <span>{label}</span><HelpTip label={String(label)} text={String(text)} />
                </div>
              </div>
            ))}
          </div>

          <div className="px-3 pt-1 text-[10.5px] font-bold uppercase tracking-wide text-muted">Успешные отправки</div>
          <div className="p-3 grid grid-cols-2 md:grid-cols-4 gap-2">
            {[
              ['Сообщения · 60 мин', data.totals.messages_last_hour, 'Сообщения, успешно отправленные всеми аккаунтами профиля за скользящие последние 60 минут. Очередь и ошибки не считаются.'],
              ['Сообщения · сегодня', data.totals.messages_today, 'Сообщения, успешно отправленные всеми аккаунтами профиля с 00:00 текущих суток по UTC.'],
              ['Авторы · 60 мин', data.totals.authors_last_hour, 'Уникальные авторы, которым хотя бы одно сообщение успешно отправлено за последние 60 минут. Повторные сообщения и отправки с разных аккаунтов не увеличивают счётчик.'],
              ['Авторы · сегодня', data.totals.authors_today, 'Уникальные авторы, которым хотя бы одно сообщение успешно отправлено с 00:00 текущих суток по UTC. Один автор считается один раз.'],
            ].map(([label, value, text]) => (
              <div key={label} className="rounded-xl border border-line bg-white px-3 py-2.5">
                <div className="text-[20px] leading-6 font-extrabold text-ink tabular-nums">{value}</div>
                <div className="mt-0.5 flex items-center gap-1 text-[11px] font-semibold text-muted">
                  <span>{label}</span><HelpTip label={String(label)} text={String(text)} />
                </div>
              </div>
            ))}
          </div>

          <div className="mx-3 mb-3 rounded-xl border border-line bg-white px-3 py-2.5 flex flex-wrap gap-x-5 gap-y-2 text-[11.5px] font-semibold text-body">
            {[
              ['Всего в общем пуле', data.proxies.total, 'Все прокси в общем пуле сайта, включая занятые и отключённые. Это не количество прокси только текущего профиля.'],
              ['Свободны', data.proxies.available, 'Активные прокси, не закреплённые ни за одним аккаунтом ни в одном профиле. Именно их можно автоматически назначить новым аккаунтам.'],
              ['В этом профиле', data.proxies.assigned_to_profile, 'Количество аккаунтов текущего профиля с закреплённым прокси. Один аккаунт использует не более одного прокси.'],
              ['Заняты во всех профилях', data.proxies.assigned, 'Прокси, уже закреплённые за аккаунтами во всех профилях сайта. Занятый прокси не выдаётся повторно, даже если он отключён.'],
              ['Отключены', data.proxies.disabled, 'Прокси, помеченные как недоступные для новых назначений. Если такой прокси уже закреплён, его аккаунт не считается рабочим.'],
            ].map(([label, value, text]) => (
              <span key={label} className="inline-flex items-center gap-1">
                <span>{label}: <b className="text-ink">{value}</b></span>
                <HelpTip label={String(label)} text={String(text)} />
              </span>
            ))}
          </div>

          <div className="bg-white border-t border-line">
            {data.accounts.length === 0 ? (
              <div className="p-3"><Empty title="Нет аккаунтов для мониторинга" text="Добавьте Telegram-аккаунты ниже; прокси закрепится автоматически" /></div>
            ) : (
              <table className="w-full table-fixed border-collapse text-left text-[12px]">
                <thead className="bg-gray-50 text-[10.5px] uppercase tracking-wide text-muted">
                  <tr>
                    <th className="w-[16%] px-2 py-2.5 font-bold break-words"><ColumnTitle label="Аккаунт" text="Username и телефон Telegram-отправителя. Внутренний ID нужен для поиска аккаунта в журналах и базе данных." /></th>
                    <th className="w-[17%] px-2 py-2.5 font-bold break-words"><ColumnTitle label="Состояние" text="«Работает» означает готовность к отправке прямо сейчас. «Нет свежей связи» означает, что сессия авторизована, но воркер не подтвердил соединение вовремя. Ниже указаны этап авторизации и код ошибки." /></th>
                    <th className="w-[12%] px-2 py-2.5 font-bold break-words"><ColumnTitle label="Прокси" text="Внутренний ID и доступность закреплённого прокси. Адрес, логин и пароль не показываются из соображений безопасности." /></th>
                    <th className="w-[19%] px-2 py-2.5 font-bold break-words"><ColumnTitle label="Сообщения" text="Количество успешно отправленных сообщений этим аккаунтом: за последние 60 минут, сегодня по UTC и за всё время. Неотправленные и ошибочные не учитываются." /></th>
                    <th className="w-[19%] px-2 py-2.5 font-bold break-words"><ColumnTitle label="Авторы" text="Количество уникальных авторов, получивших хотя бы одно успешное сообщение с этого аккаунта: за 60 минут, сегодня по UTC и за всё время." /></th>
                    <th className="w-[17%] px-2 py-2.5 font-bold break-words"><ColumnTitle label="Последняя проверка связи" text={`Когда воркер последний раз подтвердил подключение и авторизацию этой сессии. Это не время последнего сообщения. Если проверка старше ${data.health_stale_after_seconds} секунд, аккаунт считается нерабочим.`} /></th>
                  </tr>
                </thead>
                <tbody>
                  {data.accounts.map(account => (
                    <tr key={account.id} className="border-t border-line align-top">
                      <td className="px-3 py-3">
                        <div className="font-extrabold text-ink">{account.username ? `@${account.username}` : account.phone}</div>
                        <div className="text-[11px] text-muted">{account.username ? account.phone : `ID ${account.id}`}</div>
                      </td>
                      <td className="px-3 py-3">
                        <span className={'inline-flex px-2 py-1 rounded-full text-[11px] font-bold ' + (account.working ? 'bg-emerald-50 text-emerald-700' : account.authorized ? 'bg-amber-50 text-amber-800' : 'bg-gray-100 text-gray-600')}>
                          {account.working ? 'Работает' : account.authorized ? 'Нет свежей связи' : 'Не авторизован'}
                        </span>
                        <div className="mt-1 text-[10.5px] text-muted">
                          {ACCOUNT_STATUS_LABELS[account.status] ?? account.status}{account.last_error_code ? ` · ${account.last_error_code}` : ''}
                        </div>
                      </td>
                      <td className="px-2 py-3 break-words">
                        {account.proxy_id === null ? <span className="text-red-700 font-semibold">Не назначен</span> : <span className={account.proxy_enabled ? 'text-emerald-700' : 'text-red-700'}>ID {account.proxy_id} · {account.proxy_enabled ? 'активен' : 'отключён'}</span>}
                      </td>
                      <td className="px-2 py-3"><MetricValues label={`Сообщения аккаунта ${account.phone}`} values={[account.metrics.messages_last_hour, account.metrics.messages_today, account.metrics.messages_total]} /></td>
                      <td className="px-2 py-3"><MetricValues label={`Авторы аккаунта ${account.phone}`} values={[account.metrics.authors_last_hour, account.metrics.authors_today, account.metrics.authors_total]} /></td>
                      <td className="px-2 py-3 text-muted break-words">{dateTime(account.last_seen_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <div className="px-3 py-2 bg-white border-t border-line text-[10.5px] text-muted">
            Данные на: {dateTime(data.generated_at)} · наведите курсор или перейдите клавишей Tab к значку вопроса, чтобы открыть пояснение
          </div>
        </>
      )}
    </section>
  );
}
