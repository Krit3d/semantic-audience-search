import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ToastProvider } from '../../components/ui';
import { api, type BrandItem } from '../../services/api';
import BrandEditorScreen from './BrandEditorScreen';

vi.mock('../../services/api', async () => {
  const actual = await vi.importActual<typeof import('../../services/api')>('../../services/api');
  return {
    ...actual,
    api: {
      getBrand: vi.fn(),
      getEridRecords: vi.fn(),
      updateBrand: vi.fn(),
    },
  };
});

const mockedApi = vi.mocked(api);
const brand: BrandItem = {
  id: 1,
  name: 'GazGaz',
  category: 'Другое',
  status: 'Черновик',
  hue: 260,
  desc: '',
  deals_count: 0,
  shortlist_count: 0,
  kb: {
    short: '',
    products: [],
    usp: [],
    allowed: ['Первый пункт', 'Третий пункт'],
    forbidden: [],
    mentions: [],
    pay_types: [],
    requisites: {},
    logo_url: '',
    product_url: '',
    sku: '',
    gallery: [],
  },
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

async function renderRules() {
  render(
    <ToastProvider>
      <BrandEditorScreen brandId={1} onClose={vi.fn()} onOpenRegistry={vi.fn()} />
    </ToastProvider>,
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('tab', { name: /Правила для авторов/ }));
  return user;
}

function listInputs(key: string): HTMLInputElement[] {
  return Array.from(document.querySelectorAll<HTMLInputElement>(`[data-list-key="${key}"]`));
}

beforeEach(() => {
  vi.clearAllMocks();
  mockedApi.getBrand.mockResolvedValue(brand);
  mockedApi.getEridRecords.mockResolvedValue([]);
});

describe('BrandEditorScreen list editor', () => {
  it('approves the current rule on Enter and focuses a new item after it', async () => {
    const user = await renderRules();
    const firstInput = listInputs('allowed')[0];
    await user.clear(firstInput);
    await user.type(firstInput, '  Новый пункт  {Enter}');

    const inputs = listInputs('allowed');
    expect(inputs.map(input => input.value)).toEqual(['Новый пункт', '', 'Третий пункт']);
    expect(inputs[1]).toHaveFocus();

    await user.type(inputs[1], 'Следующий пункт{Enter}');
    expect(listInputs('allowed').map(input => input.value)).toEqual(['Новый пункт', 'Следующий пункт', '', 'Третий пункт']);
  });

  it('does not create duplicate empty items on Enter', async () => {
    const user = await renderRules();
    await user.click(screen.getByRole('button', { name: '+ Добавить запрет' }));
    expect(listInputs('forbidden')).toHaveLength(1);
    expect(listInputs('forbidden')[0]).toHaveFocus();

    await user.keyboard('{Enter}');
    expect(listInputs('forbidden')).toHaveLength(1);
  });
});
