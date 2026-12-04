import { describe, expect, it } from 'vitest';
import { getStagePosition, WORK_STAGES } from './data';

describe('deal stage order', () => {
  it('places delivery after negotiations and before contract signing', () => {
    expect(WORK_STAGES.map(stage => stage.name)).toEqual([
      'Первичный контакт',
      'Переговоры',
      'Доставка',
      'Подписание договора',
      'Согласование ТЗ',
      'Контент создан',
    ]);
    expect(WORK_STAGES.map(stage => stage.id)).toEqual([1, 2, 5, 4, 3, 6]);
    expect(WORK_STAGES.map(stage => getStagePosition(stage.id))).toEqual([1, 2, 3, 4, 5, 6]);
  });
});
