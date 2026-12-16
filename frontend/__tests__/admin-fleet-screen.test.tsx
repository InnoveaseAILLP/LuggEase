import React from 'react';
import { fireEvent, render, waitFor } from '@testing-library/react-native';
import AdminFleet from '../app/admin-fleet';
import { useAuth } from '../src/auth';
import { api } from '../src/api';
import { useQuery } from '@tanstack/react-query';

jest.mock('../src/auth', () => ({ useAuth: jest.fn() }));
jest.mock('../src/api', () => ({ api: jest.fn() }));
jest.mock('@tanstack/react-query', () => ({
  useQuery: jest.fn(),
  useQueryClient: () => ({ invalidateQueries: jest.fn().mockResolvedValue(undefined) }),
}));
jest.mock('../src/router', () => ({ useRouter: () => ({ back: jest.fn() }) }));
jest.mock('../src/theme', () => ({
  useTheme: () => ({ colors: { surface: '#fff', onSurface: '#111', onSurfaceTertiary: '#444', muted: '#777',
    brandPrimary: '#c50', brandTertiary: '#fee', surfaceSecondary: '#fff', border: '#ddd', error: '#d00', divider: '#eee' } }),
}));
jest.mock('../src/components/ui', () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const ReactRuntime = require('react');
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const Native = require('react-native');
  return {
    Button: (props: any) => ReactRuntime.createElement(Native.Pressable, {
      testID: props.testID ?? props.title, disabled: props.disabled || props.loading, onPress: props.onPress,
    }, ReactRuntime.createElement(Native.Text, null, props.title)),
    Card: (props: any) => ReactRuntime.createElement(Native.View, { testID: props.testID }, props.children),
    Input: (props: any) => ReactRuntime.createElement(Native.TextInput, { ...props, accessibilityLabel: props.label }),
    Row: (props: any) => ReactRuntime.createElement(Native.Text, null, `${props.label}: ${props.value}`),
    ScreenHeader: (props: any) => ReactRuntime.createElement(Native.Text, null, props.title),
    SectionTitle: (props: any) => ReactRuntime.createElement(Native.Text, null, props.children),
    inr: (value: number) => `₹${value}`,
    space: { sm: 8, md: 12, lg: 16 },
    useToast: () => jest.fn(),
  };
});

const data = {
  vehicles: [{
    vehicle_id: 'vehicle-1', registration_number: 'TN01AA1234', vehicle_type: 'mini_truck',
    make: 'Tata', model: 'Ace', year: 2024, odometer_km: 12000, partner_id: 'partner-1', maintenance_logs: [],
  }],
  partners: [{
    user_id: 'partner-1', name: 'Driver One', partner_status: 'approved', city: 'Coimbatore', bank_account_holder: 'Driver One',
    bank_account_number_masked: 'XXXX9012', bank_ifsc: 'SBIN0001234', bank_name: 'Test Bank', upi_id: 'driver@upi',
  }],
  settlements: [{
    order_id: 'order-1', partner_id: 'partner-1', partner_name: 'Driver One', quote: { partner_payout: 4500 },
    delivered_at: '2026-12-01',
  }],
};

beforeEach(() => {
  jest.clearAllMocks();
  (useAuth as jest.Mock).mockReturnValue({ user: { role: 'admin' } });
  (useQuery as jest.Mock).mockReturnValue({ data, isLoading: false, isRefetching: false });
  (api as jest.Mock).mockResolvedValue({});
});

test('admin can add fleet vehicles and append maintenance records', async () => {
  const view = render(<AdminFleet />);
  fireEvent.changeText(view.getByTestId('fleet-registration'), 'TN01BB4567');
  fireEvent.changeText(view.getByTestId('fleet-make'), 'Ashok Leyland');
  fireEvent.changeText(view.getByTestId('fleet-model'), 'Dost');
  fireEvent.press(view.getByText('Driver One'));
  fireEvent.press(view.getByTestId('add-fleet-vehicle'));

  await waitFor(() => expect(api).toHaveBeenCalledWith('/admin/vehicles', { body: expect.objectContaining({
    registration_number: 'TN01BB4567', vehicle_type: 'mini_truck', make: 'Ashok Leyland', model: 'Dost',
    year: expect.any(Number), odometer_km: 0, partner_id: 'partner-1',
  }) }));

  fireEvent.press(view.getByText('Add service'));
  fireEvent.changeText(view.getByTestId('fleet-service-type'), 'Oil change');
  fireEvent.changeText(view.getByTestId('fleet-service-cost'), '1250');
  fireEvent.press(view.getByTestId('save-maintenance-vehicle-1'));
  await waitFor(() => expect(api).toHaveBeenCalledWith('/admin/vehicles/vehicle-1/maintenance', { body: expect.objectContaining({
    service_type: 'Oil change', odometer_km: 12000, cost_paise: 125000,
  }) }));
});

test('settlements are recorded for the linked delivery partner with a UTR', async () => {
  const view = render(<AdminFleet />);
  fireEvent.press(view.getByText('Payment settlements (1)'));
  expect(view.getByText(/XXXX9012/)).toBeTruthy();
  fireEvent.changeText(view.getByTestId('settlement-utr-order-1'), 'ABC123456');
  fireEvent.press(view.getByTestId('settle-order-order-1'));
  await waitFor(() => expect(api).toHaveBeenCalledWith('/admin/orders/order-1/settle', { body: { utr: 'ABC123456' } }));
});

test('non-admin users cannot view or request fleet records', () => {
  (useAuth as jest.Mock).mockReturnValue({ user: { role: 'customer' } });
  const view = render(<AdminFleet />);
  expect(view.getByText('Administrator access is required.')).toBeTruthy();
  expect((useQuery as jest.Mock).mock.calls[0][0].enabled).toBe(false);
  expect(api).not.toHaveBeenCalled();
});
