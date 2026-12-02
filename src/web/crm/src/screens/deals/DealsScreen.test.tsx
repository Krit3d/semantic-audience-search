import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import DealsScreen from './DealsScreen';
import type { Deal } from '../../data';
import {
  api,
  type AutoOutreachPreview,
  type AutoOutreachJob,
  type BrandItem,
  type DealItem,
  type ShortlistItem,
} from '../../services/api';

vi.mock('../../services/api', async () => {
  const actual = await vi.importActual<typeof import('../../services/api')>('../../services/api');
  return {
    ...actual,
    api: {
      getShortlist: vi.fn(),
      getBrands: vi.fn(),
      previewAutoOutreach: vi.fn(),
      startAutoOutreachJob: vi.fn(),
      createDeal: vi.fn(),
      updateDeal: vi.fn(),
      removeFromShortlist: vi.fn(),
      repeatDeal: vi.fn(),
      moveVerifiedTelegramToPrimaryContact: vi.fn(),
      addVerifiedTelegramToShortlist: vi.fn(),
      moveShortlistToPrimaryContact: vi.fn(),
      movePrimaryContactToShortlist: vi.fn(),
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

const deal: Deal = {
  id: '21',
  title: 'Интеграция',
  brandId: 'Luma',
  authorId: '31',
  budget: 0,
  type: 'Reels',
  stage: 1,
  date: '14.11.2026',
  pubDate: '',
  msgs: [],
  desc: '',
  terms: '',
  exclusive: false,
  edits: 0,
  authorSummary: {
    id: '31',
    platform: 'INSTAGRAM',
    username: 'author',
    title: 'Автор',
    subscribers_count: 10000,
    static_avg_er: 4.2,
    category_path: 'Fashion',
  },
};

const preview: AutoOutreachPreview = {
  brand_id: 5,
  brand_name: 'Luma',
  total_deals: 1,
  eligible_count: 1,
  already_contacted_count: 0,
  unsupported_count: 0,
  authors: [{ deal_id: 21, account_id: 31, author_name: 'Автор', author_handle: '@author', already_contacted: false, eligible: true, unavailable_reason: null }],
  accounts: [{ id: 7, login: 'sender', brand_id: 5 }],
};

const runResult: AutoOutreachJob = {
  id: 1,
  status: 'completed',
  position: 1,
  total_count: 1,
  queued_count: 1,
  skipped_count: 0,
  failed_count: 0,
  error: null,
  created_at: '2026-11-30T12:00:00Z',
  updated_at: '2026-11-30T12:00:00Z',
  completed_at: '2026-11-30T12:00:00Z',
};

function renderScreen(onFinished = vi.fn()) {
  render(<DealsScreen
    isAdmin={true}
    deals={[deal]}
    dealsStatus="ready"
    onRetryDeals={onFinished}
    setDeals={vi.fn()}
    onOpenDeal={vi.fn()}
    onNewDeal={vi.fn()}
    onOpenComms={vi.fn()}
  />);
  return onFinished;
}

beforeEach(() => {
  mockedApi.getShortlist.mockResolvedValue([]);
  mockedApi.getBrands.mockResolvedValue([brand]);
  mockedApi.previewAutoOutreach.mockResolvedValue(preview);
  mockedApi.startAutoOutreachJob.mockResolvedValue(runResult);
});

describe('DealsScreen author navigation', () => {
  it('links only the author nickname to the permanent profile URL', async () => {
    renderScreen();

    const link = await screen.findByRole('link', { name: 'Открыть карточку автора @author' });
    expect(link).toHaveAttribute('href', '#/authors/31');
    expect(link).toHaveTextContent('@author');
    expect(link.closest('article')).not.toHaveAttribute('role', 'link');
  });
  it('shows the author name, compact ER and Russian metadata badges without a duplicate nickname', async () => {
    mockedApi.getShortlist.mockResolvedValue([{
      account_id: '31',
      added_at: '2026-11-17T12:00:00Z',
      search_query: 'бьюти блогеры',
      primary_tone: 'expert',
      author: { ...deal.authorSummary!, static_avg_er: 2.149610701022949 },
    }]);
    renderCustomDeal(null);

    const link = await screen.findByRole('link', { name: 'Открыть карточку автора Автор' });
    expect(link).toHaveTextContent('Автор');
    expect(screen.queryByText('@author')).not.toBeInTheDocument();
    expect(screen.getByText('ER 2.15%')).toBeInTheDocument();
    expect(screen.getByTitle('Запрос пользователя: бьюти блогеры')).toHaveTextContent('Запрос: бьюти блогеры');
    expect(screen.getByTitle('Формат подачи: Экспертный')).toHaveTextContent('Формат подачи: Экспертный');
    expect(screen.getByText('Запрос:')).toHaveClass('text-slate-500');
    expect(screen.getByText('Формат подачи:')).toHaveClass('text-slate-500');
    expect(screen.queryByText('Fashion')).not.toBeInTheDocument();
  });
});

describe('DealsScreen automatic outreach', () => {
  it('requires brand selection and confirmation before starting', async () => {
    const user = userEvent.setup();
    const onFinished = renderScreen();

    await user.click(await screen.findByRole('button', { name: 'Автоаутрич' }));
    expect(screen.getByRole('button', { name: 'Продолжить' })).toBeDisabled();
    expect(mockedApi.startAutoOutreachJob).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: /Luma/ }));
    expect(await screen.findByText('@sender')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Продолжить' }));

    expect(screen.getByText('Вы уверены, что хотите разослать приветственные сообщения?')).toBeInTheDocument();
    expect(mockedApi.startAutoOutreachJob).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Подтвердить и отправить' }));

    expect(mockedApi.previewAutoOutreach).toHaveBeenCalledWith(5);
    expect(mockedApi.startAutoOutreachJob).toHaveBeenCalledWith(5, [21]);
    expect(await screen.findByText('Обработка завершена')).toBeInTheDocument();
    expect(onFinished).toHaveBeenCalled();
  });

  it('selects all eligible authors, clears selection and disables contacted authors', async () => {
    const user = userEvent.setup();
    mockedApi.previewAutoOutreach.mockResolvedValue({
      ...preview,
      authors: [
        preview.authors[0],
        { deal_id: 22, account_id: 32, author_name: 'Уже contacted', author_handle: '@contacted', already_contacted: true, eligible: false, unavailable_reason: 'Аутрич уже отправлен' },
      ],
    });
    renderScreen();

    await user.click(await screen.findByRole('button', { name: 'Автоаутрич' }));
    await user.click(screen.getByRole('button', { name: /Luma/ }));
    expect(await screen.findByRole('checkbox', { name: /Автор/ })).toBeChecked();
    expect(screen.getByRole('checkbox', { name: /Уже contacted/ })).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Снять все' }));
    expect(screen.getByRole('button', { name: 'Продолжить' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'Выбрать всех' }));
    expect(screen.getByRole('checkbox', { name: /Автор/ })).toBeChecked();
    expect(screen.getByRole('button', { name: 'Продолжить' })).toBeEnabled();
  });
});

function dealItem(source: Deal, stage = source.stage): DealItem {
  return {
    id: Number(source.id),
    user_id: 1,
    account_id: source.authorId,
    title: source.title,
    parent_deal_id: null,
    stage,
    budget: source.budget,
    type: source.type,
    brand_name: source.brandId,
    pub_date: null,
    terms: null,
    created_at: '2026-11-17T12:00:00Z',
    updated_at: '2026-11-17T12:00:00Z',
    author: source.authorSummary ?? null,
    last_message: null,
    unread_count: 0,
  };
}

function renderCustomDeal(currentDeal: Deal | null, setDeals = vi.fn(), onOpenComms = vi.fn()) {
  render(<DealsScreen
    isAdmin={true}
    deals={currentDeal ? [currentDeal] : []}
    dealsStatus="ready"
    onRetryDeals={vi.fn()}
    setDeals={setDeals}
    onOpenDeal={vi.fn()}
    onNewDeal={vi.fn()}
    onOpenComms={onOpenComms}
  />);
}

describe('DealsScreen card actions', () => {
  it('moves a shortlist deal to initial contact and opens communications', async () => {
    const user = userEvent.setup();
    const setDeals = vi.fn();
    const onOpenComms = vi.fn();
    const shortlistDeal = { ...deal, stage: 7 };
    mockedApi.updateDeal.mockResolvedValue(dealItem(shortlistDeal, 1));
    renderCustomDeal(shortlistDeal, setDeals, onOpenComms);

    await user.click(await screen.findByRole('button', { name: 'Написать' }));

    expect(mockedApi.updateDeal).toHaveBeenCalledWith(21, { stage: 1 });
    expect(setDeals).toHaveBeenCalled();
    expect(onOpenComms).toHaveBeenCalledWith('31', '21');
  });

  it('creates a deal at initial contact when writing from a shortlist author', async () => {
    const user = userEvent.setup();
    const setDeals = vi.fn();
    const onOpenComms = vi.fn();
    const shortlistItem: ShortlistItem = {
      account_id: '31',
      added_at: '2026-11-17T12:00:00Z',
      search_query: 'бьюти блогеры',
      primary_tone: 'expert',
      author: deal.authorSummary ?? null,
    };
    mockedApi.getShortlist.mockResolvedValue([shortlistItem]);
    mockedApi.createDeal.mockResolvedValue(dealItem(deal, 1));
    mockedApi.removeFromShortlist.mockResolvedValue({ status: 'ok', account_id: '31' });
    renderCustomDeal(null, setDeals, onOpenComms);

    await user.click(await screen.findByRole('button', { name: 'Написать' }));

    expect(mockedApi.createDeal).toHaveBeenCalledWith({
      account_id: '31',
      title: '@author · интеграция',
      budget: 0,
      type: 'Пост',
    });
    expect(mockedApi.updateDeal).not.toHaveBeenCalled();
    expect(mockedApi.removeFromShortlist).toHaveBeenCalledWith('31');
    expect(onOpenComms).toHaveBeenCalledWith('31');
  });

  it('replaces write with repeat for completed content and creates a repeated deal', async () => {
    const user = userEvent.setup();
    const setDeals = vi.fn();
    const completedDeal = { ...deal, stage: 6 };
    mockedApi.repeatDeal.mockResolvedValue({ ...dealItem(deal, 3), id: 22, parent_deal_id: 21 });
    renderCustomDeal(completedDeal, setDeals);

    const repeatButton = await screen.findByRole('button', { name: 'Повторить сделку' });
    expect(screen.queryByRole('button', { name: 'Написать' })).not.toBeInTheDocument();
    await user.click(repeatButton);

    expect(mockedApi.repeatDeal).toHaveBeenCalledWith(21);
    expect(setDeals).toHaveBeenCalled();
  });
});


describe('DealsScreen kanban scrolling', () => {
  it('scrolls horizontally with the mouse wheel while dragging a deal', async () => {
    renderScreen();
    const board = await screen.findByTestId('kanban-board');
    Object.defineProperties(board, {
      scrollWidth: { configurable: true, value: 1900 },
      clientWidth: { configurable: true, value: 1000 },
    });
    board.scrollLeft = 0;

    const card = screen.getByTitle('Перетащите на другой этап');
    fireEvent.dragStart(card, { dataTransfer: { effectAllowed: '' } });
    const notPrevented = fireEvent.wheel(board, { deltaY: 120 });

    expect(notPrevented).toBe(false);
    expect(board.scrollLeft).toBe(120);
    expect(board).toHaveClass('scroll-none', 'overflow-y-hidden');
    expect(screen.getByRole('button', { name: 'Канбан' })).toHaveAttribute('aria-pressed', 'true');
  });
});


  it('keeps native vertical wheel scrolling inside an overflowing column', async () => {
    renderScreen();
    const board = await screen.findByTestId('kanban-board');
    Object.defineProperties(board, {
      scrollWidth: { configurable: true, value: 1900 },
      clientWidth: { configurable: true, value: 1000 },
    });
    board.scrollLeft = 100;
    const column = board.querySelector<HTMLElement>('[data-kanban-column-scroll]')!;
    Object.defineProperties(column, {
      scrollHeight: { configurable: true, value: 900 },
      clientHeight: { configurable: true, value: 400 },
    });

    const notPrevented = fireEvent.wheel(column, { deltaY: 120 });

    expect(notPrevented).toBe(true);
    expect(board.scrollLeft).toBe(100);
  });


describe('DealsScreen verified Telegram bulk move', () => {
  it('confirms and moves all verified Telegram authors without sending messages', async () => {
    const user = userEvent.setup();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    mockedApi.moveVerifiedTelegramToPrimaryContact.mockResolvedValue({
      total: 3,
      created_count: 2,
      moved_count: 1,
      skipped_count: 0,
    });
    renderCustomDeal(deal);

    await user.click(await screen.findByRole('button', { name: 'Все с Telegram → Первичный контакт' }));

    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('сообщения отправлены не будут'));
    expect(mockedApi.moveVerifiedTelegramToPrimaryContact).toHaveBeenCalledWith(undefined);
    expect(mockedApi.createDeal).not.toHaveBeenCalled();
  });
});


describe('DealsScreen shortlist preservation', () => {
  it('asks before moving the whole shortlist and does nothing on cancel', async () => {
    const user = userEvent.setup();
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    mockedApi.getShortlist.mockResolvedValue([{
      account_id: '31',
      added_at: '2026-11-17T12:00:00Z',
      search_query: null,
      primary_tone: null,
      author: deal.authorSummary ?? null,
    }]);
    renderCustomDeal(null);

    await user.click(await screen.findByRole('button', { name: 'Весь шорт-лист → Первичный контакт' }));

    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('Карточки станут сделками'));
    expect(mockedApi.moveShortlistToPrimaryContact).not.toHaveBeenCalled();
    expect(await screen.findByText('Автор')).toBeInTheDocument();
  });
});


describe('DealsScreen shortlist deal bulk move', () => {
  it('enables the bulk button when the shortlist contains only stage-seven deals', async () => {
    const user = userEvent.setup();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    mockedApi.moveShortlistToPrimaryContact.mockResolvedValue({
      total: 1,
      created_count: 0,
      moved_count: 1,
      skipped_count: 0,
    });
    renderCustomDeal({ ...deal, stage: 7 });

    const button = await screen.findByRole('button', { name: 'Весь шорт-лист → Первичный контакт' });
    expect(button).toBeEnabled();
    await user.click(button);

    expect(mockedApi.moveShortlistToPrimaryContact).toHaveBeenCalledWith();
  });
});


describe('DealsScreen primary contact to shortlist bulk action', () => {
  it('moves all primary-contact deals only after confirmation', async () => {
    const user = userEvent.setup();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    mockedApi.movePrimaryContactToShortlist.mockResolvedValue({
      total: 1,
      created_count: 0,
      moved_count: 1,
      skipped_count: 0,
    });
    const onFinished = renderScreen();

    await user.click(await screen.findByRole('button', { name: 'Первичный контакт → Шорт-лист' }));

    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('Перенести всех авторов'));
    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('сообщения отправлены не будут'));
    expect(mockedApi.movePrimaryContactToShortlist).toHaveBeenCalledWith();
    expect(onFinished).toHaveBeenCalled();
  });

  it('does nothing when the admin cancels confirmation', async () => {
    const user = userEvent.setup();
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    renderCustomDeal(deal);

    await user.click(await screen.findByRole('button', { name: 'Первичный контакт → Шорт-лист' }));

    expect(mockedApi.movePrimaryContactToShortlist).not.toHaveBeenCalled();
  });
});


describe('DealsScreen bulk actions permissions', () => {
  it('hides both bulk buttons for non-admin users', () => {
    render(<DealsScreen
      isAdmin={false}
      deals={[]}
      dealsStatus="ready"
      onRetryDeals={vi.fn()}
      setDeals={vi.fn()}
      onOpenDeal={vi.fn()}
      onNewDeal={vi.fn()}
      onOpenComms={vi.fn()}
    />);

    expect(screen.queryByRole('button', { name: 'Весь шорт-лист → Первичный контакт' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Все с Telegram → Первичный контакт' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Первичный контакт → Шорт-лист' })).not.toBeInTheDocument();
  });
});


describe('DealsScreen Telegram shortlist bulk action', () => {
  it('adds all verified Telegram authors to shortlist after confirmation', async () => {
    const user = userEvent.setup();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    mockedApi.addVerifiedTelegramToShortlist.mockResolvedValue({
      total: 3,
      created_count: 2,
      moved_count: 1,
      skipped_count: 0,
    });
    renderCustomDeal(deal);

    await user.click(await screen.findByRole('button', { name: 'Все с Telegram → Шорт-лист' }));

    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('Сделки и сообщения не изменятся'));
    expect(mockedApi.addVerifiedTelegramToShortlist).toHaveBeenCalledWith();
    expect(mockedApi.createDeal).not.toHaveBeenCalled();
  });

  it('hides the shortlist bulk button for non-admin users', () => {
    render(<DealsScreen
      isAdmin={false}
      deals={[]}
      dealsStatus="ready"
      onRetryDeals={vi.fn()}
      setDeals={vi.fn()}
      onOpenDeal={vi.fn()}
      onNewDeal={vi.fn()}
      onOpenComms={vi.fn()}
    />);

    expect(screen.queryByRole('button', { name: 'Все с Telegram → Шорт-лист' })).not.toBeInTheDocument();
  });
});
