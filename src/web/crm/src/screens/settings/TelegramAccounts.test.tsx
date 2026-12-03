import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TelegramAccounts from './TelegramAccounts';
import CommunicationAccounts from './CommunicationAccounts';
import { api, type BrandItem, type TelegramAccountItem, type TelegramMonitoring } from '../../services/api';

vi.mock('../../services/api', async () => {
  const actual = await vi.importActual<typeof import('../../services/api')>('../../services/api');
  return {
    ...actual,
    api: {
      getTelegramAccounts: vi.fn(),
      getInstagramAccounts: vi.fn(),
      getBrands: vi.fn(),
      addTelegramAccount: vi.fn(),
      bulkAddTelegramAccounts: vi.fn(),
      confirmTelegramAccount: vi.fn(),
      deleteTelegramAccount: vi.fn(),
      getTelegramMonitoring: vi.fn(),
      getTelegramProxyPool: vi.fn(),
      importTelegramProxies: vi.fn(),
    },
  };
});

const mockedApi = vi.mocked(api);
const NOW = '2026-11-25T12:00:00Z';

function account(overrides: Partial<TelegramAccountItem> = {}): TelegramAccountItem {
  return {
    id: 9,
    phone: '+79991234567',
    login: '+79991234567',
    username: null,
    brand_id: 3,
    status: 'awaiting_code',
    action_required: 'code',
    platform: 'telegram',
    provider: 'telethon',
    rotation_enabled: false,
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  };
}

function brand(): BrandItem {
  return {
    id: 3,
    name: 'Brand',
    category: 'Test',
    status: 'Активен',
    hue: 250,
    desc: '',
    deals_count: 0,
    shortlist_count: 0,
    kb: {},
    created_at: NOW,
    updated_at: NOW,
  } as BrandItem;
}

function monitoring(): TelegramMonitoring {
  return {
    profile_id: 11,
    generated_at: NOW,
    health_stale_after_seconds: 120,
    hour_start: '2026-11-25T11:00:00Z',
    day_start: '2026-11-25T00:00:00Z',
    totals: {
      accounts_total: 1,
      authorized: 1,
      working: 1,
      needs_attention: 0,
      with_proxy: 1,
      messages_total: 5,
      messages_last_hour: 2,
      messages_today: 3,
      authors_total: 4,
      authors_last_hour: 1,
      authors_today: 2,
    },
    proxies: { total: 10, available: 8, assigned: 2, assigned_to_profile: 1, disabled: 0 },
    accounts: [{
      id: 9,
      phone: '+79991234567',
      username: 'sender',
      status: 'ok',
      authorized: true,
      working: true,
      proxy_id: 5,
      proxy_enabled: true,
      last_seen_at: NOW,
      last_error_code: null,
      metrics: {
        messages_total: 5,
        messages_last_hour: 2,
        messages_today: 3,
        authors_total: 4,
        authors_last_hour: 1,
        authors_today: 2,
        last_sent_at: NOW,
      },
    }],
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  mockedApi.getTelegramAccounts.mockResolvedValue([]);
  mockedApi.getInstagramAccounts.mockResolvedValue([]);
  mockedApi.getBrands.mockResolvedValue([brand()]);
  mockedApi.getTelegramMonitoring.mockResolvedValue(monitoring());
});

afterEach(() => {
  vi.useRealTimers();
});

describe('TelegramAccounts', () => {
  it('renders empty state', async () => {
    render(<TelegramAccounts />);
    expect(await screen.findByText('Telegram-аккаунтов пока нет')).toBeInTheDocument();
  });

  it('requests a code using only phone and confirms it in the same form', async () => {
    mockedApi.addTelegramAccount.mockResolvedValue(account());
    mockedApi.confirmTelegramAccount.mockResolvedValue(account({ status: 'ok', action_required: null, rotation_enabled: true }));
    const user = userEvent.setup();
    render(<TelegramAccounts />);
    await user.click(await screen.findByRole('button', { name: 'Добавить аккаунт' }));

    const requestButton = screen.getByRole('button', { name: 'Запросить код' });
    const addButton = screen.getByRole('button', { name: 'Добавить' });
    const disabledCodeInput = screen.getByLabelText('Код из Telegram *');
    expect(requestButton).toBeDisabled();
    expect(addButton).toBeDisabled();
    expect(disabledCodeInput).toBeDisabled();
    expect(disabledCodeInput).not.toHaveAttribute('placeholder');
    expect(disabledCodeInput.compareDocumentPosition(requestButton) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByText('Сначала запросите код')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('API ID *')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('API Hash *')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Прокси (необязательно)')).not.toBeInTheDocument();

    await user.type(screen.getByLabelText('Номер телефона *'), '+79991234567');
    expect(requestButton).toBeEnabled();
    expect(addButton).toBeDisabled();
    await user.click(requestButton);
    await waitFor(() => expect(mockedApi.addTelegramAccount).toHaveBeenCalledWith({ phone: '+79991234567' }));

    const codeInput = screen.getByLabelText('Код из Telegram *');
    expect(codeInput).toBeEnabled();
    await user.type(codeInput, '12345');
    await user.click(addButton);
    await waitFor(() => expect(mockedApi.confirmTelegramAccount).toHaveBeenCalledWith(9, { code: '12345' }));
    expect(await screen.findByText('Сессия авторизована и сохранена для отправки сообщений')).toBeInTheDocument();
  });

  it('waits 60 seconds before allowing another code request', async () => {
    vi.useFakeTimers();
    mockedApi.addTelegramAccount.mockResolvedValue(account());
    render(<TelegramAccounts />);
    fireEvent.click(screen.getByRole('button', { name: 'Добавить аккаунт' }));
    fireEvent.change(screen.getByLabelText('Номер телефона *'), { target: { value: '+79991234567' } });
    fireEvent.click(screen.getByRole('button', { name: 'Запросить код' }));
    await act(async () => {});
    expect(mockedApi.addTelegramAccount).toHaveBeenCalledTimes(1);

    expect(screen.getByRole('button', { name: 'Запросить код через 60 с' })).toBeDisabled();
    await act(async () => { vi.advanceTimersByTime(59_000); });
    expect(screen.getByRole('button', { name: 'Запросить код через 1 с' })).toBeDisabled();

    await act(async () => { vi.advanceTimersByTime(1_000); });
    const requestButton = screen.getByRole('button', { name: 'Запросить код' });
    expect(requestButton).toBeEnabled();
    fireEvent.click(requestButton);
    await act(async () => {});
    expect(mockedApi.addTelegramAccount).toHaveBeenCalledTimes(2);
  });

  it('confirms a Telegram login code automatically in the accounts table', async () => {
    mockedApi.getTelegramAccounts.mockResolvedValue([account()]);
    mockedApi.confirmTelegramAccount.mockResolvedValue(account({ status: 'ok', action_required: null, rotation_enabled: true }));
    const user = userEvent.setup();
    render(<TelegramAccounts />);
    await user.type(await screen.findByLabelText('Код для +79991234567'), '12345');
    await waitFor(() => expect(mockedApi.confirmTelegramAccount).toHaveBeenCalledWith(9, { code: '12345' }));
    expect(mockedApi.confirmTelegramAccount).toHaveBeenCalledTimes(1);
    expect(await screen.findByText('Сессия авторизована и сохранена для отправки сообщений')).toBeInTheDocument();
  });

  it('requests the Telegram cloud password when 2FA is enabled', async () => {
    mockedApi.getTelegramAccounts.mockResolvedValue([account({ status: 'awaiting_password', action_required: 'password' })]);
    mockedApi.confirmTelegramAccount.mockResolvedValue(account({ status: 'ok', action_required: null, rotation_enabled: true }));
    const user = userEvent.setup();
    render(<TelegramAccounts />);
    await user.type(await screen.findByLabelText('2FA для +79991234567'), 'cloud-password');
    await user.click(screen.getByRole('button', { name: 'Подтвердить' }));
    await waitFor(() => expect(mockedApi.confirmTelegramAccount).toHaveBeenCalledWith(9, { password: 'cloud-password' }));
    expect(screen.queryByDisplayValue('cloud-password')).not.toBeInTheDocument();
  });

  it('bulk imports phone numbers into the authorization queue', async () => {
    mockedApi.bulkAddTelegramAccounts.mockResolvedValue({
      accounts: [account({ status: 'code_request_queued', action_required: null, proxy_assigned: true })],
      rejected: [],
      available_proxies: 9,
    });
    const user = userEvent.setup();
    render(<TelegramAccounts />);
    await user.click(await screen.findByRole('button', { name: 'Массовое добавление' }));
    expect(screen.getByRole('button', { name: 'Выбрать TXT или CSV' })).toBeInTheDocument();
    expect(screen.getByText(/Бренд не обязателен/)).toBeInTheDocument();
    expect(screen.getByText('Общий пул (без бренда)')).toBeInTheDocument();
    await user.type(screen.getByLabelText('Список номеров'), '+79991234567');
    await user.click(screen.getByRole('button', { name: 'Создать очередь' }));
    await waitFor(() => expect(mockedApi.bulkAddTelegramAccounts).toHaveBeenCalledWith({ content: '+79991234567' }));
    expect(await screen.findByText('В очереди на запрос кода')).toBeInTheDocument();
    expect(screen.getByText('Закреплён')).toBeInTheDocument();
  });

  it('allows admins to import an encrypted proxy pool', async () => {
    mockedApi.getTelegramProxyPool.mockResolvedValue({ total: 10, available: 10, assigned: 0, disabled: 0 });
    mockedApi.importTelegramProxies.mockResolvedValue({ imported: 1, duplicates: 0, rejected: 0, available: 10 });
    const user = userEvent.setup();
    render(<TelegramAccounts isAdmin />);
    await user.click(await screen.findByRole('button', { name: 'Прокси' }));
    await user.type(screen.getByLabelText('Список прокси'), 'socks5://proxy.invalid:1080');
    await user.click(screen.getByRole('button', { name: 'Импортировать' }));
    await waitFor(() => expect(mockedApi.importTelegramProxies).toHaveBeenCalledWith('socks5://proxy.invalid:1080'));
    expect(await screen.findByText(/Импортировано: 1/)).toBeInTheDocument();
  });

  it('deletes a Telegram account and its session', async () => {
    mockedApi.getTelegramAccounts.mockResolvedValue([account({ status: 'ok', action_required: null, rotation_enabled: true })]);
    mockedApi.deleteTelegramAccount.mockResolvedValue({ status: 'deleted', id: 9, login: '+79991234567', was_last_account: true });
    const user = userEvent.setup();
    render(<TelegramAccounts />);
    await user.click(await screen.findByRole('button', { name: 'Удалить Telegram +79991234567' }));
    expect(screen.getByText(/Будут удалены запись аккаунта и локальные файлы Telethon-сессии/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Удалить аккаунт' }));
    await waitFor(() => expect(mockedApi.deleteTelegramAccount).toHaveBeenCalledWith(9));
    expect(await screen.findByText('Telegram-аккаунтов пока нет')).toBeInTheDocument();
  });

  it('shows explained account, proxy and delivery metrics only to an administrator', async () => {
    const user = userEvent.setup();
    render(<TelegramAccounts isAdmin />);

    expect(await screen.findByRole('heading', { name: 'Мониторинг Telegram' })).toBeInTheDocument();
    expect(screen.getByText('@sender')).toBeInTheDocument();
    expect(screen.getByText('Работает')).toBeInTheDocument();
    expect(screen.getByText('ID 5 · активен')).toBeInTheDocument();
    const messages = screen.getByRole('group', { name: /Сообщения аккаунта \+79991234567/ });
    expect(messages).toHaveTextContent('60 мин: 2');
    expect(messages).toHaveTextContent('Сегодня: 3');
    expect(messages).toHaveTextContent('Всего: 5');
    const authors = screen.getByRole('group', { name: /Авторы аккаунта \+79991234567/ });
    expect(authors).toHaveTextContent('60 мин: 1');
    expect(authors).toHaveTextContent('Сегодня: 2');
    expect(authors).toHaveTextContent('Всего: 4');

    const help = screen.getByRole('button', { name: 'Подсказка: Работают сейчас' });
    await user.hover(help);
    const tooltip = screen.getByText(/Только они доступны воркеру для отправки/);
    expect(tooltip).toHaveClass('fixed', 'block');
    expect(help).toHaveAttribute('aria-expanded', 'true');
    help.focus();
    expect(help).toHaveFocus();
    expect(help).toHaveAttribute('aria-describedby');

    const table = screen.getByRole('table');
    expect(table).toHaveClass('table-fixed');
    expect(table).not.toHaveClass('min-w-[1120px]');
    expect(table.parentElement).not.toHaveClass('overflow-x-auto');
    expect(mockedApi.getTelegramMonitoring).toHaveBeenCalledTimes(1);
  });
});

describe('CommunicationAccounts', () => {
  it('keeps Instagram available and switches to Telegram tab', async () => {
    const user = userEvent.setup();
    render(<CommunicationAccounts />);
    expect(await screen.findByText('Instagram через Bridgit')).toBeInTheDocument();
    expect(mockedApi.getInstagramAccounts).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('tab', { name: 'Telegram' }));
    expect(await screen.findByText('Telegram через Telethon')).toBeInTheDocument();
    expect(mockedApi.getTelegramAccounts).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('tab', { name: 'Instagram' }));
    expect(await screen.findByText('Instagram через Bridgit')).toBeInTheDocument();
  });
});
