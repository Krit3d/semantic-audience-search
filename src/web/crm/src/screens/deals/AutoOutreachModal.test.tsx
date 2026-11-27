import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AutoOutreachModal from './AutoOutreachModal';
import { api, type AutoOutreachPreview, type BrandItem } from '../../services/api';

vi.mock('../../services/api', async () => {
  const actual = await vi.importActual<typeof import('../../services/api')>('../../services/api');
  return {
    ...actual,
    api: {
      previewAutoOutreach: vi.fn(),
      runAutoOutreach: vi.fn(),
    },
  };
});

const mockedApi = vi.mocked(api);

const brand: BrandItem = {
  id: 5,
  name: 'Luma',
  category: 'Косметика',
  status: 'Активен',
  hue: 235,
  desc: 'Уходовая косметика',
  deals_count: 1,
  shortlist_count: 0,
  kb: {
    short: 'Мягкий уход',
    products: [],
    usp: [],
    allowed: [],
    forbidden: [],
    mentions: [],
    pay_types: [],
    requisites: {},
    logo_url: '',
    product_url: '',
    sku: '',
    gallery: [],
  },
  created_at: '2026-11-14T12:00:00Z',
  updated_at: '2026-11-14T12:00:00Z',
};

const preview: AutoOutreachPreview = {
  brand_id: 5,
  brand_name: 'Luma',
  total_deals: 1,
  eligible_count: 1,
  already_contacted_count: 0,
  unsupported_count: 0,
  authors: [{
    deal_id: 21,
    account_id: 31,
    author_name: 'Автор 21',
    author_handle: '@verified_author',
    already_contacted: false,
    eligible: true,
    unavailable_reason: null,
  }],
  accounts: [{ id: 7, login: '+79990000000', brand_id: null }],
};

function renderModal() {
  return render(<AutoOutreachModal brands={[brand]} onClose={vi.fn()} onFinished={vi.fn()} />);
}

beforeEach(() => {
  vi.clearAllMocks();
  mockedApi.previewAutoOutreach.mockResolvedValue(preview);
});

describe('AutoOutreachModal Telegram accounts and authors', () => {
  it('shows the missing authorized Telegram account state and blocks continuation', async () => {
    const user = userEvent.setup();
    mockedApi.previewAutoOutreach.mockResolvedValue({ ...preview, accounts: [] });
    renderModal();

    await user.click(screen.getByRole('button', { name: /Luma/ }));

    expect(await screen.findByText('Нет авторизованных Telegram-аккаунтов в ротации.')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: /Автор 21/ })).toBeChecked();
    expect(screen.getByRole('button', { name: 'Продолжить' })).toBeDisabled();
  });

  it('keeps every primary-contact author visible but selects only eligible Telegram targets', async () => {
    const user = userEvent.setup();
    mockedApi.previewAutoOutreach.mockResolvedValue({
      ...preview,
      total_deals: 3,
      eligible_count: 1,
      already_contacted_count: 1,
      unsupported_count: 1,
      authors: [
        preview.authors[0],
        {
          deal_id: 22,
          account_id: 32,
          author_name: 'Автор 22',
          author_handle: '@instagram_author',
          already_contacted: false,
          eligible: false,
          unavailable_reason: 'Нет подтверждённого Telegram',
        },
        {
          deal_id: 23,
          account_id: 33,
          author_name: 'Автор 23',
          author_handle: '@replied_author',
          already_contacted: true,
          eligible: false,
          unavailable_reason: 'Автор уже ответил',
        },
      ],
    });
    renderModal();

    await user.click(screen.getByRole('button', { name: /Luma/ }));

    expect(await screen.findByRole('checkbox', { name: /Автор 21/ })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: /Автор 22/ })).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: /Автор 23/ })).toBeDisabled();
    expect(screen.getByText('Нет подтверждённого Telegram')).toBeInTheDocument();
    expect(screen.getByText('Автор уже ответил')).toBeInTheDocument();
    expect(screen.getByText('Выбрано: 1')).toBeInTheDocument();
  });
});
