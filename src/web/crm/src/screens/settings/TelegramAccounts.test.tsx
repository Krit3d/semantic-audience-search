import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TelegramAccounts from './TelegramAccounts';
import CommunicationAccounts from './CommunicationAccounts';
import { api, type BrandItem, type TelegramAccountItem } from '../../services/api';

vi.mock('../../services/api', async () => {
  const actual = await vi.importActual<typeof import('../../services/api')>('../../services/api');
  return {
    ...actual,
    api: {
      getTelegramAccounts: vi.fn(),
      getInstagramAccounts: vi.fn(),
      getBrands: vi.fn(),
      addTelegramAccount: vi.fn(),
      confirmTelegramAccount: vi.fn(),
      deleteTelegramAccount: vi.fn(),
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

beforeEach(() => {
  vi.clearAllMocks();
  mockedApi.getTelegramAccounts.mockResolvedValue([]);
  mockedApi.getInstagramAccounts.mockResolvedValue([]);
  mockedApi.getBrands.mockResolvedValue([brand()]);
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

  it('confirms a Telegram login code', async () => {
    mockedApi.getTelegramAccounts.mockResolvedValue([account()]);
    mockedApi.confirmTelegramAccount.mockResolvedValue(account({ status: 'ok', action_required: null, rotation_enabled: true }));
    const user = userEvent.setup();
    render(<TelegramAccounts />);
    await user.click(await screen.findByRole('button', { name: 'Ввести код' }));
    await user.type(screen.getByLabelText('Код из Telegram *'), '12345');
    await user.click(screen.getByRole('button', { name: 'Подтвердить код' }));
    await waitFor(() => expect(mockedApi.confirmTelegramAccount).toHaveBeenCalledWith(9, { code: '12345' }));
    expect(await screen.findByText('Сессия авторизована и сохранена для отправки сообщений')).toBeInTheDocument();
  });

  it('requests the Telegram cloud password when 2FA is enabled', async () => {
    mockedApi.getTelegramAccounts.mockResolvedValue([account({ status: 'awaiting_password', action_required: 'password' })]);
    mockedApi.confirmTelegramAccount.mockResolvedValue(account({ status: 'ok', action_required: null, rotation_enabled: true }));
    const user = userEvent.setup();
    render(<TelegramAccounts />);
    await user.click(await screen.findByRole('button', { name: 'Ввести облачный пароль' }));
    await user.type(screen.getByLabelText('Облачный пароль *'), 'cloud-password');
    await user.click(screen.getByRole('button', { name: 'Подтвердить пароль' }));
    await waitFor(() => expect(mockedApi.confirmTelegramAccount).toHaveBeenCalledWith(9, { password: 'cloud-password' }));
    expect(screen.queryByDisplayValue('cloud-password')).not.toBeInTheDocument();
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
