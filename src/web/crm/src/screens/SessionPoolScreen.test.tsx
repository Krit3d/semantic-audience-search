import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ToastProvider } from '../components/ui';
import SessionPoolScreen from './SessionPoolScreen';
import { api, type AdminSessionListResponse, type AdminTelegramSession } from '../services/api';

vi.mock('../services/api', async () => {
  const actual = await vi.importActual<typeof import('../services/api')>('../services/api');
  return {
    ...actual,
    api: {
      getAdminTelegramSessions: vi.fn(),
      registerAdminTelegramSessions: vi.fn(),
      uploadAdminTelegramSession: vi.fn(),
      moveAdminTelegramSession: vi.fn(),
      setAdminTelegramSessionEnabled: vi.fn(),
      getAdminTelegramProxies: vi.fn(),
      importAdminTelegramProxies: vi.fn(),
      assignAdminTelegramProxies: vi.fn(),
      bulkCreateAdminTelegramSessions: vi.fn(),
      confirmAdminTelegramSession: vi.fn(),
      requestNewAdminTelegramSessionCode: vi.fn(),
    },
  };
});

const mockedApi = vi.mocked(api);
const NOW = '2026-12-03T12:00:00Z';

function session(overrides: Partial<AdminTelegramSession> = {}): AdminTelegramSession {
  return {
    id: 7,
    alias: 'Contact 007',
    phone_mask: '+7 ••• ••• •• 45 67',
    proxy_display: '192.0.2.10:8080',
    location: 'pool',
    status: 'paused',
    enabled: false,
    health: 'paused',
    restart_required: false,
    last_heartbeat_at: NOW,
    last_error_code: null,
    processed_total: 12,
    validations_total: 8,
    auth_status: 'ok',
    last_auth_error: null,
    ...overrides,
  };
}

function response(item = session()): AdminSessionListResponse {
  return {
    summary: { total: 1, available: 0, assigned: 0, paused: 1, errors: 0, online: 0, restart_required: 0 },
    sessions: [item],
  };
}

function renderScreen() {
  return render(<ToastProvider><SessionPoolScreen /></ToastProvider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  mockedApi.getAdminTelegramSessions.mockResolvedValue(response());
});

describe('SessionPoolScreen', () => {
  it('shows only masked phone and moves a paused session', async () => {
    mockedApi.moveAdminTelegramSession.mockResolvedValue({
      session: session({ location: 'contact', status: 'assigned', restart_required: true }),
      duplicate: false,
    });
    const user = userEvent.setup();
    renderScreen();

    expect(await screen.findByText('Contact 007')).toBeInTheDocument();
    expect(screen.getByText('+7 ••• ••• •• 45 67')).toBeInTheDocument();
    expect(screen.queryByText('+79991234567')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Перенести' }));
    await user.click(screen.getByRole('button', { name: 'Подтвердить перенос' }));
    await waitFor(() => expect(mockedApi.moveAdminTelegramSession).toHaveBeenCalledWith(7, 'contact'));
  });

  it('does not allow moving an enabled session and pauses it first', async () => {
    mockedApi.getAdminTelegramSessions.mockResolvedValue(response(session({ enabled: true, status: 'assigned', health: 'online' })));
    mockedApi.setAdminTelegramSessionEnabled.mockResolvedValue({
      session: session({ enabled: false, status: 'paused', health: 'paused' }),
      duplicate: false,
    });
    const user = userEvent.setup();
    renderScreen();

    expect(await screen.findByRole('button', { name: 'Перенести' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Приостановить' }));
    await waitFor(() => expect(mockedApi.setAdminTelegramSessionEnabled).toHaveBeenCalledWith(7, false));
  });

  it('uploads a session pair and sends metadata without exposing the phone in the list', async () => {
    mockedApi.uploadAdminTelegramSession.mockResolvedValue({ session: session(), duplicate: false });
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByRole('button', { name: 'Загрузить сессию' }));
    await user.type(screen.getByLabelText('Понятное имя *'), 'New contact');
    await user.type(screen.getByLabelText('Телефон *'), '+79991234567');
    await user.type(screen.getByLabelText('Proxy URL *'), 'http://user:pass@192.0.2.10:8080');
    const sqlite = new File(['SQLite format 3\0test'], 'new.session', { type: 'application/octet-stream' });
    const config = new File(['{"api_id":1,"api_hash":"hash"}'], 'new.json', { type: 'application/json' });
    await user.upload(screen.getByLabelText(/Файл \.session/), sqlite);
    await user.upload(screen.getByLabelText(/JSON-конфиг/), config);
    await user.click(screen.getByRole('button', { name: 'Загрузить и зарегистрировать' }));

    await waitFor(() => expect(mockedApi.uploadAdminTelegramSession).toHaveBeenCalledTimes(1));
    const payload = mockedApi.uploadAdminTelegramSession.mock.calls[0][0];
    expect(payload.alias).toBe('New contact');
    expect(payload.phone).toBe('+79991234567');
    expect(payload.session_file).toBe(sqlite);
    expect(payload.config_file).toBe(config);
  });

  it('bulk creates sessions and confirms a Telegram code', async () => {
    const awaiting = session({ id: 8, alias: 'Contact 008', auth_status: 'awaiting_code' });
    mockedApi.bulkCreateAdminTelegramSessions.mockResolvedValue({ accounts: [awaiting], rejected: [] });
    mockedApi.confirmAdminTelegramSession.mockResolvedValue({
      session: session({ id: 8, alias: 'Contact 008', auth_status: 'ok', enabled: true, restart_required: true }),
      duplicate: false,
    });
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByRole('button', { name: 'Массовая авторизация' }));
    await user.type(screen.getByLabelText('Список номеров'), '+79991234567\n+79991234568');
    await user.click(screen.getByRole('button', { name: 'Выделить прокси и запросить коды' }));
    await waitFor(() => expect(mockedApi.bulkCreateAdminTelegramSessions).toHaveBeenCalledWith('+79991234567\n+79991234568', 'contact', 4));

    await user.type(screen.getByLabelText('Код для Contact 008'), '12345');
    await waitFor(() => expect(mockedApi.confirmAdminTelegramSession).toHaveBeenCalledWith(8, { code: '12345' }));
  });

  it('applies pasted phone-code pairs in bulk', async () => {
    const awaiting = session({ id: 8, alias: 'Contact 008', auth_status: 'awaiting_code' });
    mockedApi.bulkCreateAdminTelegramSessions.mockResolvedValue({ accounts: [awaiting], rejected: [] });
    mockedApi.confirmAdminTelegramSession.mockResolvedValue({
      session: session({ id: 8, alias: 'Contact 008', auth_status: 'ok', enabled: true }),
      duplicate: false,
    });
    const user = userEvent.setup();
    renderScreen();

    await user.click(await screen.findByRole('button', { name: 'Массовая авторизация' }));
    await user.type(screen.getByLabelText('Список номеров'), '+79991234567');
    await user.click(screen.getByRole('button', { name: 'Выделить прокси и запросить коды' }));
    await user.type(await screen.findByLabelText('Массовая вставка кодов'), '4567 12345');
    await user.click(screen.getByRole('button', { name: 'Применить коды' }));
    await waitFor(() => expect(mockedApi.confirmAdminTelegramSession).toHaveBeenCalledWith(8, { code: '12345' }));
  });

  it('shows proxy availability and assignment process', async () => {
    mockedApi.getAdminTelegramProxies.mockResolvedValue({
      summary: { total: 2, available: 1, assigned: 1, disabled: 0, online: 1 },
      proxies: [
        { id: 1, display: '192.0.2.10:8080', enabled: true, health: 'online', assigned_session_id: 7, assigned_alias: 'Contact 007', assigned_location: 'contact', last_check_at: NOW, last_error_code: null },
        { id: 2, display: '192.0.2.11:8080', enabled: true, health: 'unknown', assigned_session_id: null, assigned_alias: null, assigned_location: null, last_check_at: null, last_error_code: null },
      ],
    });
    const user = userEvent.setup();
    renderScreen();

    await user.click(screen.getByRole('button', { name: 'Прокси' }));
    expect((await screen.findAllByText('192.0.2.10:8080')).length).toBeGreaterThan(0);
    expect(screen.getByText('Contact 007 · Обработка контактов')).toBeInTheDocument();
    expect(screen.getByText('Свободен')).toBeInTheDocument();
  });
});
