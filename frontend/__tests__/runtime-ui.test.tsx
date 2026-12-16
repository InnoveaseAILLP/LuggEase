import React from 'react';
import {act, fireEvent, render} from '@testing-library/react-native';
import {Image, Text} from 'react-native';
import {
  Button, Card, Icon, inr, Input, Row, ScreenHeader, SectionTitle, StatusBadge,
  Stepper, ToastProvider, useToast,
} from '../src/components/ui';
import {BrandIcon} from '../src/components/brand-icon';
import {OrderCard} from '../src/components/order-card';
import {useRouter} from '../src/router';
import {signaturePadHTML} from '../src/components/signature-pad-html';

jest.mock('../src/router', () => ({useRouter: jest.fn()}));
jest.mock('react-native-safe-area-context', () => ({useSafeAreaInsets: () => ({top: 2, bottom: 3})}));
jest.mock('@react-native-vector-icons/material-design-icons/static', () => ({MaterialDesignIcons: () => null}));
jest.mock('react-native-reanimated', () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const N = require('react-native');
  return {__esModule: true, default: {View: N.View}, FadeInDown: {}};
});

const order = {
  order_id: 'ORDER-1', is_test: true, status: 'paid', pickup_address: 'Pickup', drop_address: 'Drop',
  move_date: '2026-12-01',
  quote: {
    items: [{qty: 2}], vehicle: {icon: 'truck', name: 'Mini truck'}, distance_km: 12,
    total_weight_kg: 50, service_type: 'pack_and_shift', partner_payout: 1900, grand_total: 2000,
  },
  payment_plan: {paid_paise: 100000, total_paise: 200000},
} as any;

test('shared layout controls render variants and expose their callbacks', () => {
  const onPress = jest.fn();
  const view = render(<>
    <Button title="Primary" onPress={onPress} icon="check" />
    <Button title="Busy" loading />
    <Button title="Disabled" disabled />
    <Button title="Secondary" variant="secondary" compact />
    <Button title="Outlined" variant="outline" />
    <Button title="Danger" variant="danger" />
    <Card testID="test-card"><Text>card body</Text></Card>
    <Input label="Name" multiline placeholder="Enter name" />
    <Input placeholder="No label" />
    <StatusBadge status="pending_payment" testID="status" />
    <ScreenHeader title="Screen" subtitle="Details" testID="test-screen" onBack={onPress} />
    <ScreenHeader title="No back" />
    <SectionTitle>Section</SectionTitle>
    <Row label="Total" value="₹10" bold testID="total" />
  </>);
  fireEvent.press(view.getByText('Primary'));
  fireEvent.press(view.getByTestId('test-screen-back-button'));
  expect(onPress).toHaveBeenCalledTimes(2);
  expect(view.getByTestId('test-card')).toBeTruthy();
  expect(view.getByLabelText('Name').props.multiline).toBe(true);
  expect(view.getByTestId('status').props.children).toBeTruthy();
  expect(view.getByTestId('total')).toBeTruthy();
});

test('stepper clamps decrements, formats values, and increments by the configured step', () => {
  const onChange = jest.fn();
  const view = render(<Stepper value={1.5} min={0.5} step={0.5} format={(v) => `${v}h`} testID="hours" onChange={onChange} />);
  expect(view.getByTestId('hours-value').props.children).toBe('1.5h');
  fireEvent.press(view.getByTestId('hours-minus'));
  fireEvent.press(view.getByTestId('hours-plus'));
  expect(onChange.mock.calls).toEqual([[1], [2]]);
  view.rerender(<Stepper value={0.5} min={0.5} testID="floor" onChange={onChange} />);
  expect(view.getByTestId('floor-minus').props.accessibilityState.disabled).toBe(true);
  fireEvent.press(view.getByTestId('floor-minus'));
  expect(onChange).toHaveBeenCalledTimes(2);
});

test('toast provider displays and expires notifications and INR formatting handles grouping', () => {
  jest.useFakeTimers();
  function Harness() {
    const toast = useToast();
    return <Button title="Show toast" onPress={() => toast('Saved', 'success')} />;
  }
  const view = render(<ToastProvider><Harness /></ToastProvider>);
  fireEvent.press(view.getByText('Show toast'));
  expect(view.getByTestId('toast-message').props.children).toBe('Saved');
  act(() => jest.advanceTimersByTime(3200));
  expect(view.queryByTestId('toast-message')).toBeNull();
  view.unmount();
  jest.useRealTimers();
  expect(inr(123456.78)).toBe('₹1,23,456.78');
  expect(inr(-1234, 0)).toBe('-₹1,234');
});

test('brand art, signature markup, and order cards retain their runtime content and actions', () => {
  const push = jest.fn();
  (useRouter as jest.Mock).mockReturnValue({push});
  const view = render(<>
    <BrandIcon size={64} />
    <OrderCard order={order} showPayout />
  </>);
  const image = view.UNSAFE_getByType(Image);
  expect(image.props.accessibilityLabel).toBe('LuggEase');
  expect(image.props.style[0]).toMatchObject({width: 64, height: 64});
  fireEvent.press(view.getByTestId('order-card-ORDER-1'));
  expect(push).toHaveBeenCalledWith('/order/ORDER-1');
  expect(view.getByTestId('order-payout-ORDER-1')).toBeTruthy();
  expect(view.getByText(/Simulated credit/)).toBeTruthy();
  expect(signaturePadHTML).toContain('Clear signature');
  expect(Icon).toBeTruthy();
});
