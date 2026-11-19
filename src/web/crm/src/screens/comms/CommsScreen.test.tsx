import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import CommsScreen from './CommsScreen';
import { api, type CommunicationAccountAvailability, type CommunicationChannelItem, type DealMessageItem } from '../../services/api';

vi.mock('../../services/api', async () => {
  const actual = await vi.importActual<typeof import('../../services/api')>('../../services/api');
  return {
    ...actual,
    api: {
      getCommunicationAccountAvailability: vi.fn(),
      getCommunications: vi.fn(),
      getCreatorMessages: vi.fn(),
      getCreators: vi.fn(),
      initCommunication: vi.fn(),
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
});

afterEach(() => {
  vi.useRealTimers();
});

describe('CommsScreen Instagram availability', () => {
  it('keeps history read-only while the only account is being verified', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability());
    renderScreen();

    expect(await screen.findByText('Не добавлен ни один Instagram-аккаунт. История сообщений доступна только для просмотра.')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Не добавлен ни один Instagram-аккаунт')).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Прикрепить файл' })).toBeDisabled();
    expect(screen.getByRole('heading', { name: 'Instagram-аккаунты не добавлены' })).toBeInTheDocument();
  });

  it('enables messaging only after a working account is confirmed', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability({ working_accounts: 1, has_working_account: true }));
    renderScreen();

    await screen.findByText('Нет активных чатов');
    expect(screen.queryByText('Не добавлен ни один Instagram-аккаунт. История сообщений доступна только для просмотра.')).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText('Сообщение для …')).toBeEnabled();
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
  it('disables every channel except Instagram Direct in the channel selector', async () => {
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

    fireEvent.click(await screen.findByRole('button', { name: 'Instagram Direct' }));

    expect(screen.getAllByRole('button', { name: 'Instagram Direct' })).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Telegram · скоро' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'WhatsApp · скоро' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'E-mail · скоро' })).toBeDisabled();
  });

  it('selects Instagram Direct by default for a legacy Telegram chat', async () => {
    mockedApi.getCommunicationAccountAvailability.mockResolvedValue(availability({ working_accounts: 1, has_working_account: true }));
    mockedApi.getCommunications.mockResolvedValue([channel({ channel_type: 'telegram' })]);
    renderScreen();

    expect(await screen.findByRole('button', { name: 'Instagram Direct' })).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('Telegram')).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText('Сообщение для @author…')).toBeEnabled();
    expect(screen.queryByPlaceholderText('Доступен только Instagram Direct')).not.toBeInTheDocument();
    expect(mockedApi.getCreatorMessages).toHaveBeenCalledWith('31', 'instagram');
  });

  it('shows every channel except Instagram as unavailable when starting a chat', async () => {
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
    expect(await screen.findByRole('button', { name: 'В Instagram' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Telegram · скоро' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'WhatsApp · скоро' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'E-mail · скоро' })).toBeDisabled();
    expect(mockedApi.initCommunication).not.toHaveBeenCalled();
  });
});
