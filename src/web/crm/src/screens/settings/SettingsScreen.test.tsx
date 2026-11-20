import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ToastProvider } from '../../components/ui';
import { api, type CreatorRecord, type ShortlistItem } from '../../services/api';
import SettingsScreen from './SettingsScreen';

vi.mock('../../services/api', async () => {
  const actual = await vi.importActual<typeof import('../../services/api')>('../../services/api');
  return {
    ...actual,
    api: {
      getBrands: vi.fn(),
      getCreators: vi.fn(),
      getShortlist: vi.fn(),
      getEridRecords: vi.fn(),
      getPublications: vi.fn(),
      getSubscription: vi.fn(),
      setShortlistSelection: vi.fn(),
      exportShortlist: vi.fn(),
      findSimilarAuthors: vi.fn(),
    },
  };
});

const mockedApi = vi.mocked(api);

const creators: CreatorRecord[] = [
  {
    id: 'creator-1',
    accountid: 'account-1',
    username: 'first',
    name: 'Первый автор',
    platform: 'Instagram',
    is_shortlisted: false,
  },
  {
    id: 'creator-2',
    accountid: 'account-2',
    username: 'second',
    name: 'Второй автор',
    platform: 'Instagram',
    is_shortlisted: true,
  },
];

const shortlist: ShortlistItem[] = [{
  account_id: 'account-2',
  added_at: '2026-01-01T00:00:00Z',
  search_query: null,
  primary_tone: null,
  author: null,
}];

function renderAuthors() {
  window.location.hash = '#/settings?tab=authors';
  return render(
    <ToastProvider>
      <SettingsScreen user={null} onOpenBrand={vi.fn()} onUserUpdated={vi.fn()} />
    </ToastProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockedApi.getBrands.mockResolvedValue([]);
  mockedApi.getCreators.mockResolvedValue(creators);
  mockedApi.getShortlist.mockResolvedValue(shortlist);
  mockedApi.getEridRecords.mockResolvedValue([]);
  mockedApi.getPublications.mockResolvedValue([]);
  mockedApi.getSubscription.mockRejectedValue(new Error('not available'));
  mockedApi.setShortlistSelection.mockImplementation(async (accountId, isShortlisted) => ({
    status: 'ok',
    account_id: accountId,
    is_shortlisted: isShortlisted,
  }));
});

describe('SettingsScreen authors shortlist', () => {
  it('keeps selected rows and does not reload settings after shortlist toggles', async () => {
    const user = userEvent.setup();
    renderAuthors();

    const firstCheckbox = await screen.findByRole('checkbox', { name: 'Выбрать @first' });
    await user.click(firstCheckbox);
    expect(screen.getByText('Выбрано: 1')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Добавить @first в шорт-лист' }));
    expect(await screen.findByRole('button', { name: 'Убрать @first из шорт-листа' })).toHaveAttribute('aria-pressed', 'true');
    expect(firstCheckbox).toBeChecked();
    expect(screen.getByText('Выбрано: 1')).toBeInTheDocument();
    expect(screen.getByText('2 авторов · 2 в шорт-листе')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Убрать @second из шорт-листа' }));
    expect(await screen.findByRole('button', { name: 'Добавить @second в шорт-лист' })).toHaveAttribute('aria-pressed', 'false');
    expect(firstCheckbox).toBeChecked();
    expect(screen.getByText('Выбрано: 1')).toBeInTheDocument();
    expect(screen.getByText('2 авторов · 1 в шорт-листе')).toBeInTheDocument();

    expect(mockedApi.setShortlistSelection).toHaveBeenNthCalledWith(1, 'account-1', true);
    expect(mockedApi.setShortlistSelection).toHaveBeenNthCalledWith(2, 'account-2', false);
    expect(mockedApi.getBrands).toHaveBeenCalledTimes(1);
    expect(mockedApi.getCreators).toHaveBeenCalledTimes(1);
    expect(mockedApi.getShortlist).toHaveBeenCalledTimes(1);
    expect(mockedApi.getEridRecords).toHaveBeenCalledTimes(1);
    expect(mockedApi.getPublications).toHaveBeenCalledTimes(1);
  });

  it('rolls back a failed toggle without clearing selected rows', async () => {
    mockedApi.setShortlistSelection.mockRejectedValueOnce(new Error('request failed'));
    const user = userEvent.setup();
    renderAuthors();

    const firstCheckbox = await screen.findByRole('checkbox', { name: 'Выбрать @first' });
    await user.click(firstCheckbox);
    await user.click(screen.getByRole('button', { name: 'Добавить @first в шорт-лист' }));

    expect(await screen.findByText('Не удалось сохранить состояние шорт-листа')).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Добавить @first в шорт-лист' })).toHaveAttribute('aria-pressed', 'false');
    });
    expect(firstCheckbox).toBeChecked();
    expect(screen.getByText('Выбрано: 1')).toBeInTheDocument();
    expect(mockedApi.getCreators).toHaveBeenCalledTimes(1);
    expect(mockedApi.getShortlist).toHaveBeenCalledTimes(1);
  });
});
