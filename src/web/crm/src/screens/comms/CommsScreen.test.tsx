import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import CommsScreen from './CommsScreen';
import type { Deal } from '../../data';
import { api, type CommunicationAccountAvailability, type CommunicationChannelItem, type DealItem, type DealMessageItem } from '../../services/api';

vi.mock('../../services/api', async () => {
  const actual = await vi.importActual<typeof import('../../services/api')>('../../services/api');
  return {
    ...actual,
    api: {
      getCommunicationAccountAvailability: vi.fn(),
      getCommunications: vi.fn(),
      getCreatorMessages: vi.fn(),
      getDealMessages: vi.fn(),
      getCreators: vi.fn(),
      initCommunication: vi.fn(),
      replaceDealChannel: vi.fn(),
    },
  };
});

const mockedApi = vi.mocked(api);

function availability(overrides: Partial<CommunicationAccountAvailability> = {}): CommunicationAccountAvailability {
  return {
    total_accounts: 1,
    working_accounts: 0,
    has_working_account: false,
    ...overrides,
  };
}

function channel(overrides: Partial<CommunicationChannelItem> = {}): CommunicationChannelItem {
  return {
    id: '31',
    deal_id: null,
    author_id: '31',
    author_name: 'Автор',
    author_handle: '@author',
    platform: 'instagram',
    deal_title: null,
    stage: null,
    last_message: 'Диалог начат',
    last_message_time: '2026-11-18T12:00:00Z',
    unread_count: 0,
    is_archived: false,
    channel_type: 'instagram',
    ...overrides,
  };
}

function incomingMessage(): DealMessageItem {
  return {
    id: 91,
    account_id: '31',
    sender_type: 'creator',
    text: 'Ответ автора',
    is_read: false,
    created_at: '2026-11-18T12:01:00Z',
    channel_type: 'instagram',
    external_message_id: 'ig-100',
  };
}

function renderScreen() {
  return render(<CommsScreen deals={[]} user={null} onOpenSettings={vi.fn()} />);
}

beforeEach(() => {
  Object.defineProperty(Element.prototype, 'scrollTo', { value: vi.fn(), writable: true });
  mockedApi.getCommunications.mockResolvedValue([]);
  mockedApi.getCreatorMessages.mockResolvedValue([]);
  mockedApi.getDealMessages.mockResolvedValue([]);
});

afterEach(() => {
  vi.useRealTimers();
});

describe('CommsScreen Telegram notice and Instagram disabled state', () => {
  it('shows the Telegram account notice and matching yellow composer warning', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability());
    renderScreen();

    expect(await screen.findByRole('heading', { name: 'Telegram-аккаунты не добавлены' })).toBeInTheDocument();
    expect(screen.getByText('Сейчас не добавлен ни один Telegram-аккаунт. Добавьте аккаунт в разделе «Аккаунты для связи», чтобы писать сообщения. История переписки доступна и без аккаунта.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Открыть аккаунты для связи' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Позже' }));
    expect(screen.queryByRole('heading', { name: 'Telegram-аккаунты не добавлены' })).not.toBeInTheDocument();
    expect(screen.getByText('Не добавлен ни один Telegram-аккаунт. История сообщений доступна только для просмотра.')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Для отправки доступен только Telegram')).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Прикрепить файл' })).toBeDisabled();
  });

  it('hides the notice when an authorized Telegram account exists', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability({ working_accounts: 1, has_working_account: true }));
    renderScreen();

    expect(await screen.findByText('Нет активных чатов')).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Telegram-аккаунты не добавлены' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Открыть аккаунты для связи' })).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText('Для отправки доступен только Telegram')).toBeDisabled();
  });
});

describe('CommsScreen outreach status', () => {
  it('clearly distinguishes sent outreach from an author reply', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability({ working_accounts: 1, has_working_account: true }));
    mockedApi.getCommunications.mockResolvedValue([channel({ outreach_status: 'sent' })]);
    renderScreen();

    expect(await screen.findAllByText('Аутрич отправлен')).toHaveLength(2);
    expect(screen.queryByText('Автор ответил')).not.toBeInTheDocument();
  });

  it('shows the reply status instead of sent outreach', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability({ working_accounts: 1, has_working_account: true }));
    mockedApi.getCommunications.mockResolvedValue([channel({ outreach_status: 'replied' })]);
    renderScreen();

    expect(await screen.findAllByText('Автор ответил')).toHaveLength(2);
    expect(screen.queryByText('Аутрич отправлен')).not.toBeInTheDocument();
  });
});

describe('CommsScreen incoming messages', () => {
  it('shows a new author reply in the list and open chat without reloading', async () => {
    vi.useFakeTimers();
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability({ working_accounts: 1, has_working_account: true }));
    mockedApi.getCommunications.mockResolvedValue([channel()]);
    renderScreen();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getAllByText('@author').length).toBeGreaterThan(0);

    mockedApi.getCommunications.mockResolvedValue([
      channel({
        last_message: 'Ответ автора',
        last_message_time: '2026-11-18T12:01:00Z',
        unread_count: 1,
      }),
    ]);
    mockedApi.getCreatorMessages.mockResolvedValue([incomingMessage()]);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });

    expect(screen.getAllByText('Ответ автора')).toHaveLength(2);
  });
});

describe('CommsScreen channel availability', () => {
  it('selects verified Telegram by default and disables every other channel', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability({ working_accounts: 1, has_working_account: true }));
    mockedApi.getCommunications.mockResolvedValue([channel({
      available_channels: [
        { channel_type: 'instagram', channel_target: 'author' },
        { channel_type: 'telegram', channel_target: 'author_tg' },
        { channel_type: 'whatsapp', channel_target: '+79990000000' },
        { channel_type: 'email', channel_target: 'author@example.com' },
      ],
    })]);
    renderScreen();

    const telegram = await screen.findByRole('button', { name: 'Telegram' });
    expect(telegram).toHaveClass('border-sky-200', 'bg-sky-50', 'text-sky-700');
    fireEvent.click(telegram);

    expect(screen.getAllByRole('button', { name: 'Telegram' })).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Instagram Direct · скоро' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'WhatsApp · скоро' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'E-mail · скоро' })).toBeDisabled();
    expect(screen.getByPlaceholderText('Сообщение для @author…')).toBeEnabled();
    expect(mockedApi.getCreatorMessages).toHaveBeenCalledWith('31', 'telegram');
  });

  it('always shows Telegram by default but disables it without a verified contact', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability({ working_accounts: 1, has_working_account: true }));
    mockedApi.getCommunications.mockResolvedValue([channel({
      channel_type: 'telegram',
      available_channels: [{ channel_type: 'instagram', channel_target: 'author' }],
    })]);
    renderScreen();

    const telegram = await screen.findByRole('button', { name: 'Telegram' });
    expect(telegram).toHaveAttribute('aria-expanded', 'false');
    expect(telegram).toHaveClass('border-gray-200', 'bg-gray-100', 'text-gray-400');
    expect(telegram).not.toHaveClass('bg-sky-50', 'text-sky-700');
    fireEvent.click(telegram);

    expect(screen.getByRole('button', { name: 'Telegram · скоро' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Instagram Direct · скоро' })).toBeDisabled();
    expect(screen.getByPlaceholderText('У автора нет подтверждённого Telegram-контакта')).toBeDisabled();
    expect(mockedApi.getCreatorMessages).toHaveBeenCalledWith('31', 'telegram');
  });

  it('always shows Telegram when starting a chat but disables it without a verified contact', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability({ working_accounts: 1, has_working_account: true }));
    mockedApi.getCreators.mockResolvedValue([{
      id: '31',
      accountid: '31',
      name: 'Автор',
      instagram: 'author',
      telegram_personal: 'author_tg',
      phone: '+79990000000',
      email: 'author@example.com',
    }]);
    renderScreen();

    fireEvent.click(await screen.findByRole('button', { name: 'Новый чат' }));
    expect(await screen.findByRole('button', { name: 'Telegram · скоро' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Instagram · скоро' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'В Telegram' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'WhatsApp · скоро' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'E-mail · скоро' })).toBeDisabled();
    expect(mockedApi.initCommunication).not.toHaveBeenCalled();
  });

  it('enables Telegram when starting a chat with a verified contact', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability({ working_accounts: 1, has_working_account: true }));
    mockedApi.getCreators.mockResolvedValue([{
      id: '31',
      accountid: '31',
      name: 'Автор',
      instagram: 'author',
      telegram_personal: 'legacy_unverified',
      telegram_verified_target: '@verified_author',
      telegram_verified_contacts: [{ telegram_id: '100', username: 'verified_author', role: 'personal', status: 'reachable' }],
    }]);
    mockedApi.initCommunication.mockResolvedValue(channel());
    renderScreen();

    fireEvent.click(await screen.findByRole('button', { name: 'Новый чат' }));
    const telegram = await screen.findByRole('button', { name: 'В Telegram' });
    expect(telegram).toBeEnabled();
    fireEvent.click(telegram);
    expect(mockedApi.initCommunication).toHaveBeenCalledWith('31', 'telegram');
  });
});


describe('CommsScreen Telegram account replacement', () => {
  it('replaces the sender for the active Telegram channel', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability({ working_accounts: 2, has_working_account: true }));
    mockedApi.getCommunications.mockResolvedValue([channel({
      deal_id: 21,
      channel_type: 'telegram',
      available_channels: [{ channel_type: 'telegram', channel_target: '@verified_author' }],
    })]);
    mockedApi.replaceDealChannel.mockResolvedValue({
      communication_state: 'recontact_required',
      primary_thread_id: 52,
    } as DealItem);
    const activeDeal = { id: '21', authorId: '31', stage: 1 } as Deal;

    render(<CommsScreen deals={[activeDeal]} user={null} onOpenSettings={vi.fn()} />);

    const replace = await screen.findByRole('button', { name: 'Заменить аккаунт' });
    fireEvent.click(replace);

    expect(mockedApi.replaceDealChannel).toHaveBeenCalledWith(21);
  });
});

describe('CommsScreen deal stages', () => {
  it('shows delivery using its stable stage id without changing the active deal', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability({ working_accounts: 1, has_working_account: true }));
    mockedApi.getCommunications.mockResolvedValue([channel({
      deal_id: 21,
      stage: 5,
      channel_type: 'telegram',
      available_channels: [{ channel_type: 'telegram', channel_target: '@verified_author' }],
    })]);
    const activeDeal = { id: '21', authorId: '31', stage: 5, budget: 0 } as Deal;

    render(<CommsScreen deals={[activeDeal]} user={null} onOpenSettings={vi.fn()} initialAuthorId="31" initialDealId="21" />);

    expect(await screen.findByText('Доставка')).toBeInTheDocument();
    expect(mockedApi.getDealMessages).toHaveBeenCalledWith(21);
    expect(screen.queryByText('Согласование ТЗ')).not.toBeInTheDocument();
  });
});
