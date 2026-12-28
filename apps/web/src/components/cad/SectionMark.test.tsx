import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { documentSection } from '@/lib/documentSections';

import { SectionMark } from './SectionMark';

const mount = (name: string) =>
  render(<SectionMark section={documentSection(name, 'pdf').section} />);

describe('SectionMark', () => {
  it.each([
    ['КАМ0925-П-АР1.1.pdf', 'АР'],
    ['КАМ0925-П-КР2.pdf', 'КР'],
    ['Корпус 1-РД-КЖ3.pdf', 'КР'],
  ])('%s - раздел %s, у скринридера - со словом «Раздел»', (name, mark) => {
    mount(name);
    expect(screen.getByText(mark)).toBeInTheDocument();
    expect(screen.getByText(`Раздел ${mark}`)).toBeInTheDocument();
  });

  it.each(['План 3 этажа.pdf', 'КАМ0925-П-ИОС2.1.pdf'])('%s - пометки нет', (name) => {
    expect(mount(name).container).toBeEmptyDOMElement();
  });

  it('документ ещё не прочитан - пометки нет', () => {
    expect(render(<SectionMark section={null} />).container).toBeEmptyDOMElement();
  });
});
