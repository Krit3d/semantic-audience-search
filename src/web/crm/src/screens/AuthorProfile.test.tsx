import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AuthorProfile from './AuthorProfile';
import { api, type CreatorProfileDetail } from '../services/api';

vi.mock('../services/api', async () => {
  const actual = await vi.importActual<typeof import('../services/api')>('../services/api');
  return {
    ...actual,
    api: { getCreatorProfile: vi.fn() },
  };
});

const mockedApi = vi.mocked(api);

const profile: CreatorProfileDetail = {
  id: '31',
  platform: 'Instagram',
  username: 'author',
  title: 'Автор',
  description: null,
  subscribers_count: 10000,
  static_avg_er: 0,
  category_path: 'Fashion',
  country: null,
  city: null,
  gender: null,
  status: 'Свободен',
  profile_url: 'https://instagram.com/author',
  cpm: 0,
  avg_reach: 0,
  deals_count: 0,
  search_query: 'мотоциклы путешествия',
  rating: null,
  roas: null,
  on_time: null,
  market_cpm: null,
  market_er: null,
  posts: [],
};

function renderProfile() {
  return render(<AuthorProfile
    authorId="31"
    deals={[]}
    onBack={vi.fn()}
    onNewDeal={vi.fn()}
    onOpenDeal={vi.fn()}
    onOpenComms={vi.fn()}
  />);
}

beforeEach(() => {
  mockedApi.getCreatorProfile.mockResolvedValue(profile);
});

describe('AuthorProfile statistics', () => {
  it('shows the user query instead of niche and keeps unavailable metrics empty', async () => {
    renderProfile();

    expect(await screen.findByText('мотоциклы путешествия')).toBeInTheDocument();
    expect(screen.getByText('Запрос:')).toBeInTheDocument();
    expect(screen.queryByText('Ниша:')).not.toBeInTheDocument();
    expect(screen.getAllByText('Ожидаем данные')).toHaveLength(3);
    expect(screen.queryByText('B')).not.toBeInTheDocument();
    expect(screen.queryByText(/рынок 220/)).not.toBeInTheDocument();
  });

  it('refreshes metrics when new data arrives', async () => {
    mockedApi.getCreatorProfile
      .mockResolvedValueOnce(profile)
      .mockResolvedValueOnce({
        ...profile,
        static_avg_er: 4.2,
        rating: 'A',
        roas: 3.1,
        on_time: 92,
        market_cpm: 220,
        market_er: 3.5,
        cpm: 180,
      });
    renderProfile();
    await screen.findByText('мотоциклы путешествия');

    fireEvent.focus(window);

    await waitFor(() => expect(mockedApi.getCreatorProfile).toHaveBeenCalledTimes(2));
    expect(await screen.findByText('A')).toBeInTheDocument();
    expect(screen.getByText('3.1x')).toBeInTheDocument();
    expect(screen.getByText('92%')).toBeInTheDocument();
    expect(screen.getByText(/рынок 220/)).toBeInTheDocument();
  });
});
