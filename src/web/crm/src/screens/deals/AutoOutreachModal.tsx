import { useEffect, useState } from 'react';
import { AlertTriangle, ArrowLeft, CheckCircle2, Loader2, Send, Sparkles, X } from 'lucide-react';
import { Btn, Modal, useToast } from '../../components/ui';
import {
  api,
  ApiError,
  type AutoOutreachJob,
  type AutoOutreachPreview,
  type BrandItem,
} from '../../services/api';

type Step = 'brand' | 'confirm' | 'result';

export default function AutoOutreachModal({ brands, onClose, onFinished }: {
  brands: BrandItem[];
  onClose: () => void;
  onFinished: () => void;
}) {
  const toast = useToast();
  const [step, setStep] = useState<Step>('brand');
  const [brandId, setBrandId] = useState<number | null>(null);
  const [preview, setPreview] = useState<AutoOutreachPreview | null>(null);
  const [result, setResult] = useState<AutoOutreachJob | null>(null);
  const [selectedDealIds, setSelectedDealIds] = useState<Set<number>>(new Set());
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  const close = () => {
    if (!submitting) onClose();
  };

  useEffect(() => {
    if (!result || (result.status !== 'pending' && result.status !== 'running')) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      api.getAutoOutreachJob(result.id).then(job => {
        if (cancelled) return;
        setResult(job);
        if (job.status === 'completed') {
          onFinished();
          toast('ok', `Рассылка завершена: в очередь добавлено ${job.queued_count} сообщений`);
        }
      }).catch(cause => {
        if (!cancelled) setError(cause instanceof ApiError ? cause.message : 'Не удалось обновить прогресс рассылки');
      });
    }, 2000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [result?.id, result?.status]);

  const selectBrand = async (id: number) => {
    if (loading || submitting) return;
    setBrandId(id);
    setPreview(null);
    setSelectedDealIds(new Set());
    setError('');
    setLoading(true);
    try {
      const response = await api.previewAutoOutreach(id);
      setPreview(response);
      setSelectedDealIds(new Set(response.authors.filter(author => author.eligible).map(author => author.deal_id)));
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Не удалось подготовить предпросмотр рассылки');
    } finally {
      setLoading(false);
    }
  };

  const submit = async () => {
    if (!brandId || !preview || submitting || !selectedDealIds.size || !preview.accounts.length) return;
    setSubmitting(true);
    setError('');
    try {
      const response = await api.startAutoOutreachJob(brandId, Array.from(selectedDealIds));
      setResult(response);
      setStep('result');
      if (response.status === 'completed') onFinished();
      toast('ok', `Фоновая рассылка запущена для ${response.total_count} авторов`);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Не удалось запустить автоматическую рассылку');
    } finally {
      setSubmitting(false);
    }
  };

  const accounts = preview?.accounts ?? [];
  const selectedBrand = brands.find(item => item.id === brandId);

  return (
    <Modal onClose={close} w="max-w-xl">
      <div className="px-5 py-4 border-b border-gray-100 flex items-start gap-3">
        <span className="w-9 h-9 rounded-xl bg-violet-50 text-violet-600 flex items-center justify-center shrink-0">
          <Sparkles size={18} />
        </span>
        <div className="min-w-0">
          <h3 className="text-[17px] font-bold text-gray-900">Автоматический аутрич</h3>
          <p className="text-[12.5px] font-medium text-gray-500 mt-1">
            {step === 'brand' && 'Выберите бренд, от лица которого DeepSeek подготовит приветственные сообщения.'}
            {step === 'confirm' && 'Проверьте параметры перед постановкой сообщений в очередь.'}
            {step === 'result' && (result?.status === 'completed' ? 'Рассылка завершена.' : 'Рассылка выполняется в фоне. Окно можно закрыть.')}
          </p>
        </div>
        <button type="button" onClick={close} disabled={submitting} aria-label="Закрыть"
          className="ml-auto w-8 h-8 rounded-lg text-gray-400 hover:bg-gray-100 hover:text-gray-600 flex items-center justify-center disabled:opacity-40">
          <X size={17} />
        </button>
      </div>

      <div className="px-5 py-4 overflow-y-auto">
        {step === 'brand' && (
          <>
            <div className="text-[11.5px] font-bold text-gray-500 uppercase tracking-wide mb-2">Бренд</div>
            {brands.length === 0 ? (
              <div className="rounded-xl border border-dashed border-gray-300 bg-gray-50 px-4 py-6 text-center text-[13px] font-medium text-gray-500">
                Сначала создайте бренд в настройках.
              </div>
            ) : (
              <div className="grid gap-2 max-h-[220px] overflow-y-auto pr-1">
                {brands.map(brand => (
                  <button key={brand.id} type="button" onClick={() => { void selectBrand(brand.id); }}
                    aria-pressed={brandId === brand.id} disabled={loading}
                    className={`text-left rounded-xl border px-3.5 py-3 transition-colors ${brandId === brand.id ? 'border-indigo-400 bg-indigo-50 ring-2 ring-indigo-100' : 'border-gray-200 bg-white hover:border-indigo-200 hover:bg-indigo-50/40'}`}>
                    <span className="block text-[13.5px] font-bold text-gray-900">{brand.name}</span>
                    <span className="block text-[12px] font-medium text-gray-500 mt-0.5">{brand.category}</span>
                  </button>
                ))}
              </div>
            )}

            {loading && <div className="mt-4 text-[13px] font-semibold text-gray-500">Проверяем авторов и пул аккаунтов…</div>}

            {preview && !loading && (
              <div className="mt-4 rounded-xl border border-gray-200 bg-gray-50/70 p-3.5">
                <div className="flex items-center justify-between gap-3">
                  <span className="text-[13px] font-bold text-gray-800">Авторы на этапе «Первичный контакт»</span>
                  <span className="text-[13px] font-extrabold text-indigo-600 tabular-nums">Выбрано: {selectedDealIds.size}</span>
                </div>
                <div className="flex items-center gap-2 mt-2 mb-2">
                  <button type="button" onClick={() => setSelectedDealIds(new Set(preview.authors.filter(author => author.eligible).map(author => author.deal_id)))}
                    className="text-[11.5px] font-bold text-indigo-600 hover:text-indigo-800">Выбрать всех</button>
                  <span className="text-gray-300">·</span>
                  <button type="button" onClick={() => setSelectedDealIds(new Set())}
                    className="text-[11.5px] font-bold text-gray-500 hover:text-gray-800">Снять все</button>
                </div>
                {preview.authors.length > 0 ? (
                  <div className="max-h-[240px] overflow-y-auto rounded-lg border border-gray-200 bg-white divide-y divide-gray-100">
                    {preview.authors.map(author => {
                      const checked = selectedDealIds.has(author.deal_id);
                      return (
                        <label key={author.deal_id} className={`flex items-center gap-3 px-3 py-2.5 ${author.eligible ? 'cursor-pointer hover:bg-indigo-50/40' : 'bg-gray-100 text-gray-400 cursor-not-allowed'}`}>
                          <input type="checkbox" checked={checked} disabled={!author.eligible}
                            onChange={() => setSelectedDealIds(previous => {
                              const next = new Set(previous);
                              if (next.has(author.deal_id)) next.delete(author.deal_id);
                              else next.add(author.deal_id);
                              return next;
                            })}
                            className="w-4 h-4 rounded border-gray-300 text-indigo-600 focus:ring-indigo-200 disabled:opacity-50" />
                          <span className="min-w-0 flex-1">
                            <span className={`block text-[12.5px] font-bold truncate ${author.eligible ? 'text-gray-800' : 'text-gray-400'}`}>{author.author_name}</span>
                            <span className="block text-[11px] font-medium truncate">{author.author_handle}</span>
                          </span>
                          {!author.eligible && <span className="text-[10.5px] font-semibold text-right">{author.unavailable_reason}</span>}
                        </label>
                      );
                    })}
                  </div>
                ) : (
                  <div className="rounded-lg border border-dashed border-gray-300 bg-white px-3 py-5 text-center text-[12.5px] font-medium text-gray-500">На этом этапе пока нет авторов.</div>
                )}
                <div className="text-[11.5px] font-bold text-gray-500 uppercase tracking-wide mt-4 mb-2">
                  Аккаунты в порядке ротации
                </div>
                {accounts.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {accounts.map((account, index) => (
                      <span key={account.id} className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-emerald-200 bg-emerald-50 text-[12px] font-bold text-emerald-700">
                        <span className="text-emerald-400">{index + 1}.</span>@{account.login}
                      </span>
                    ))}
                  </div>
                ) : (
                  <div className="text-[12.5px] font-semibold text-red-600">Нет авторизованных Telegram-аккаунтов в ротации.</div>
                )}
                {accounts.length === 1 && selectedDealIds.size > 1 && (
                  <p className="text-[11.5px] font-medium text-amber-700 mt-2">В пуле один аккаунт: все новые авторы получат сообщения с него.</p>
                )}
              </div>
            )}
          </>
        )}

        {step === 'confirm' && preview && (
          <>
            <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3.5 flex items-start gap-3">
              <AlertTriangle size={19} className="text-amber-600 shrink-0 mt-0.5" />
              <div>
                <h4 className="text-[14px] font-bold text-amber-900">Вы уверены, что хотите разослать приветственные сообщения?</h4>
                <p className="text-[12.5px] font-medium leading-relaxed text-amber-800 mt-1">
                  Для {selectedDealIds.size} авторов будут созданы уникальные сообщения от бренда «{preview.brand_name}» и поставлены в очередь отправки. После запуска остановить эту операцию из интерфейса нельзя.
                </p>
              </div>
            </div>
            <dl className="grid grid-cols-2 gap-3 mt-4">
              <div className="rounded-xl bg-gray-50 px-3.5 py-3">
                <dt className="text-[11px] font-bold text-gray-400 uppercase">Бренд</dt>
                <dd className="text-[13.5px] font-bold text-gray-900 mt-1">{selectedBrand?.name ?? preview.brand_name}</dd>
              </div>
              <div className="rounded-xl bg-gray-50 px-3.5 py-3">
                <dt className="text-[11px] font-bold text-gray-400 uppercase">Получатели</dt>
                <dd className="text-[13.5px] font-bold text-gray-900 mt-1">{selectedDealIds.size}</dd>
              </div>
            </dl>
            <div className="mt-4">
              <div className="text-[11.5px] font-bold text-gray-500 uppercase tracking-wide mb-2">Будут использованы аккаунты</div>
              <div className="rounded-xl border border-gray-200 divide-y divide-gray-100">
                {accounts.map((account, index) => (
                  <div key={account.id} className="px-3.5 py-2.5 flex items-center gap-2 text-[13px] font-semibold text-gray-700">
                    <span className="w-5 h-5 rounded-md bg-indigo-50 text-indigo-600 flex items-center justify-center text-[11px] font-bold">{index + 1}</span>
                    @{account.login}
                    <span className="ml-auto text-[11px] font-bold text-emerald-600">готов</span>
                  </div>
                ))}
              </div>
              <p className="text-[11.5px] font-medium text-gray-500 leading-relaxed mt-2">
                Для каждого нового автора аккаунты применяются по очереди. Внутри уже существующего канала сохраняется закреплённый аккаунт.
              </p>
            </div>
          </>
        )}

        {step === 'result' && result && (
          <div>
            <div className={`rounded-xl border px-4 py-4 flex items-start gap-3 ${result.status === 'failed' ? 'border-red-200 bg-red-50' : 'border-emerald-200 bg-emerald-50'}`}>
              {result.status === 'completed' ? <CheckCircle2 size={21} className="text-emerald-600 shrink-0" /> : <Loader2 size={21} className="text-emerald-600 shrink-0 animate-spin" />}
              <div className="w-full">
                <h4 className="text-[14px] font-bold text-emerald-900">
                  {result.status === 'completed' ? 'Обработка завершена' : result.status === 'failed' ? 'Обработка остановлена' : 'Выполняется фоновая рассылка'}
                </h4>
                <p className="text-[12.5px] font-medium text-emerald-800 mt-1">
                  Обработано: {result.position} из {result.total_count} · в очередь: {result.queued_count} · пропущено: {result.skipped_count} · с ошибкой: {result.failed_count}
                </p>
                <div className="mt-3 h-2 rounded-full bg-white/80 overflow-hidden">
                  <div className="h-full bg-emerald-500 transition-all" style={{ width: `${result.total_count ? Math.min(100, result.position / result.total_count * 100) : 0}%` }} />
                </div>
                {result.error && <p className="mt-2 text-[12px] font-medium text-red-700">{result.error}</p>}
              </div>
            </div>
          </div>
        )}

        {error && <div role="alert" className="mt-4 rounded-xl border border-red-200 bg-red-50 px-3.5 py-3 text-[12.5px] font-semibold text-red-700">{error}</div>}
      </div>

      <div className="flex justify-between items-center gap-2 px-5 py-3 border-t border-gray-100">
        {step === 'confirm' ? (
          <Btn variant="ghost" disabled={submitting} onClick={() => { setStep('brand'); setError(''); }}><ArrowLeft size={14} />Назад</Btn>
        ) : <span />}
        <div className="flex gap-2">
          <Btn variant="secondary" disabled={submitting} onClick={close}>{step === 'result' ? 'Закрыть' : 'Отмена'}</Btn>
          {step === 'brand' && (
            <Btn disabled={!preview || loading || !selectedDealIds.size || !accounts.length} onClick={() => { setStep('confirm'); setError(''); }}>
              Продолжить
            </Btn>
          )}
          {step === 'confirm' && (
            <Btn disabled={submitting} onClick={() => { void submit(); }}>
              <Send size={14} />{submitting ? 'Подготавливаем…' : 'Подтвердить и отправить'}
            </Btn>
          )}
        </div>
      </div>
    </Modal>
  );
}
