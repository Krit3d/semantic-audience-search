import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ProfileCard from './ProfileCard';
import { ToastProvider } from '../../components/ui';
import { api } from '../../services/api';

vi.mock('../../services/api', async () => {
  const actual = await vi.importActual<typeof import('../../services/api')>('../../services/api');
  return {
    ...actual,
    api: {
      updateProfile: vi.fn(),
      updateUser: vi.fn(),
    },
  };
});

const mockedApi = vi.mocked(api);
const initialUser = { id: 1, email: 'owner@example.com', name: 'Владелец', full_name: null, phone: '+79123456789', is_admin: false };

function renderCard(onUserUpdated = vi.fn()) {
  render(<ToastProvider><ProfileCard user={initialUser} onUserUpdated={onUserUpdated} /></ToastProvider>);
  return onUserUpdated;
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('ProfileCard', () => {
  it('shows the login, email, unset real name and phone', () => {
    renderCard();
    expect(screen.getByText('Владелец')).toBeInTheDocument();
    expect(screen.getByText('E-mail: owner@example.com')).toBeInTheDocument();
    expect(screen.getByText('Имя: не задано')).toBeInTheDocument();
    expect(screen.getByText('Телефон: +79123456789')).toBeInTheDocument();
  });

  it('allows editing login and real name while email stays read-only', async () => {
    renderCard();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Изменить' }));

    expect(screen.getByLabelText('Логин')).toBeEnabled();
    expect(screen.getByLabelText('Логин')).toHaveValue('Владелец');
    expect(screen.getByLabelText('Имя')).toBeEnabled();
    expect(screen.getByLabelText('Имя')).toHaveValue('');
    expect(screen.getByLabelText('E-mail')).toBeDisabled();
  });

  it('saves edited login, real name and phone', async () => {
    const updated = { ...initialUser, name: 'owner', full_name: 'Мария', phone: '+79998887766' };
    mockedApi.updateProfile.mockResolvedValue(updated);
    const onUserUpdated = vi.fn();
    renderCard(onUserUpdated);
    const user = userEvent.setup();

    await user.click(screen.getByRole('button', { name: 'Изменить' }));
    await user.clear(screen.getByLabelText('Логин'));
    await user.type(screen.getByLabelText('Логин'), 'owner');
    await user.type(screen.getByLabelText('Имя'), 'Мария');
    await user.clear(screen.getByLabelText('Номер телефона'));
    await user.type(screen.getByLabelText('Номер телефона'), '+7 999 888-77-66');
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));

    await waitFor(() => expect(mockedApi.updateProfile).toHaveBeenCalledWith({ name: 'owner', full_name: 'Мария', phone: '+7 999 888-77-66' }));
    expect(mockedApi.updateUser).toHaveBeenCalledWith(updated);
    expect(onUserUpdated).toHaveBeenCalledWith(updated);
    expect(await screen.findByText('Имя: Мария')).toBeInTheDocument();
    expect(await screen.findByText('Телефон: +79998887766')).toBeInTheDocument();
  });

  it('requires a login before submitting', async () => {
    renderCard();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Изменить' }));
    await user.clear(screen.getByLabelText('Логин'));
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Укажите логин');
    expect(mockedApi.updateProfile).not.toHaveBeenCalled();
  });
});
