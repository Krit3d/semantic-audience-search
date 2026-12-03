import { Instagram, MessagesSquare, Send } from 'lucide-react';
import { useState } from 'react';
import InstagramAccounts from './InstagramAccounts';
import TelegramAccounts from './TelegramAccounts';

type AccountPlatform = 'instagram' | 'telegram';

export default function CommunicationAccounts({ isAdmin = false }: { isAdmin?: boolean }) {
  const [platform, setPlatform] = useState<AccountPlatform>('instagram');

  const tabClass = (active: boolean) =>
    'inline-flex items-center justify-center gap-2 h-9 px-4 rounded-lg text-[13px] transition-colors ' +
    (active ? 'bg-white text-ink font-bold shadow-sm' : 'text-gray-600 font-semibold hover:text-gray-900');

  return (
    <section aria-labelledby="communication-accounts-title" className="bg-white border border-line rounded-[14px] overflow-hidden">
      <div className="px-4 pt-3.5 pb-3 flex flex-wrap items-center gap-3 border-b border-slate-100">
        <span className="w-9 h-9 rounded-[10px] bg-brand-50 text-brand-600 flex items-center justify-center"><MessagesSquare size={18} /></span>
        <div className="min-w-0">
          <h2 id="communication-accounts-title" className="m-0 text-[16px] font-extrabold text-ink">Аккаунты для связи</h2>
          <p className="m-0 text-[12px] text-muted">Подключение аккаунтов для сообщений авторам</p>
        </div>
        <div role="tablist" aria-label="Платформа аккаунта" className="flex p-[3px] gap-0.5 rounded-[10px] bg-[#eef0f4] ml-auto">
          <button type="button" role="tab" aria-selected={platform === 'instagram'} aria-controls="instagram-accounts-panel" onClick={() => setPlatform('instagram')} className={tabClass(platform === 'instagram')}>
            <Instagram size={15} />Instagram
          </button>
          <button type="button" role="tab" aria-selected={platform === 'telegram'} aria-controls="telegram-accounts-panel" onClick={() => setPlatform('telegram')} className={tabClass(platform === 'telegram')}>
            <Send size={15} />Telegram
          </button>
        </div>
      </div>
      <div id={platform === 'instagram' ? 'instagram-accounts-panel' : 'telegram-accounts-panel'} role="tabpanel">
        {platform === 'instagram' ? <InstagramAccounts embedded /> : <TelegramAccounts isAdmin={isAdmin} />}
      </div>
    </section>
  );
}
