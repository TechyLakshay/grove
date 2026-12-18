import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Mascot } from './Mascot';

function draw(props: Partial<Parameters<typeof Mascot>[0]> = {}) {
  const { container } = render(
    <Mascot kind="sprout" color="#4CCB98" size={120} label="Grove" {...props} />,
  );
  return container.querySelector('.mascot') as HTMLElement;
}

describe('Mascot moods', () => {
  it('blinks and breathes when relaxed', () => {
    const mascot = draw();
    expect(mascot.className).toContain('mascot--idle');
    expect(mascot.className).toContain('mascot--blinks');
    expect(mascot.className).toContain('mascot--alive');
    expect(mascot.querySelectorAll('.mascot__eyes ellipse')).toHaveLength(2);
  });

  it('shows thought dots while thinking', () => {
    const mascot = draw({ mood: 'thinking' });
    expect(mascot.querySelectorAll('.mascot__dots circle')).toHaveLength(3);
  });

  it('closes its eyes into happy arcs', () => {
    const mascot = draw({ mood: 'happy' });
    expect(mascot.querySelectorAll('.mascot__eyes ellipse')).toHaveLength(0);
    expect(mascot.querySelectorAll('.mascot__eyes path')).toHaveLength(2);
  });

  it('shows a worry drop when something went wrong', () => {
    expect(draw({ mood: 'oops' }).querySelector('.mascot__drop')).not.toBeNull();
  });

  it('stays still in rows of choices, and only blinks when small', () => {
    expect(draw({ animated: false }).className).not.toContain('mascot--blinks');
    const small = draw({ size: 28 });
    expect(small.className).toContain('mascot--blinks');
    expect(small.className).not.toContain('mascot--alive');
  });

  it('gives each drawing its own gradient, so two on a page never clash', () => {
    const { container } = render(
      <>
        <Mascot kind="acorn" color="#FF7A6B" size={60} />
        <Mascot kind="acorn" color="#3BA9F5" size={60} />
      </>,
    );
    const ids = [...container.querySelectorAll('radialGradient')].map((node) => node.id);
    expect(new Set(ids).size).toBe(2);
  });
});
