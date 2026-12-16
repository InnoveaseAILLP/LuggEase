import React from 'react';
import { fireEvent, render, waitFor } from '@testing-library/react-native';
import AdminFleet from '../app/admin-fleet';
import { useAuth } from '../src/auth';
import { api } from '../src/api';
import { useQuery } from '@tanstack/react-query';

const mockToast = jest.fn();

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
    ScreenHeader: (props: any) => ReactRuntime.createElement(Native.Pressable, {testID: 'fleet-screen-back', onPress: props.onBack}, ReactRuntime.createElement(Native.Text, null, props.title)),
    SectionTitle: (props: any) => ReactRuntime.createElement(Native.Text, null, props.children),
    inr: (value: number) => `₹${value}`,
    space: { sm: 8, md: 12, lg: 16 },
    useToast: () => mockToast,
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
  mockToast.mockReset();
  (useAuth as jest.Mock).mockReturnValue({ user: { role: 'admin' } });
  (useQuery as jest.Mock).mockReturnValue({ data, isLoading: false, isRefetching: false });
  (api as jest.Mock).mockResolvedValue({});
});

test('admin can add fleet vehicles and append maintenance records', async () => {
  const view = render(<AdminFleet />);
  await expect((useQuery as jest.Mock).mock.calls[0][0].queryFn()).resolves.toEqual({});
  expect(api).toHaveBeenCalledWith('/admin/fleet');
  (api as jest.Mock).mockClear();
  fireEvent.press(view.getByTestId('fleet-screen-back'));
  fireEvent.press(view.getByText('Vehicle inventory'));
  fireEvent.changeText(view.getByTestId('fleet-registration'), 'TN01BB4567');
  fireEvent.changeText(view.getByTestId('fleet-make'), 'Ashok Leyland');
  fireEvent.changeText(view.getByTestId('fleet-model'), 'Dost');
  fireEvent.changeText(view.getByTestId('fleet-year'), '2025');
  fireEvent.changeText(view.getByTestId('fleet-odometer'), '12000');
  fireEvent.press(view.getByText('Driver One'));
  fireEvent.press(view.getByTestId('add-fleet-vehicle'));

  await waitFor(() => expect(api).toHaveBeenCalledWith('/admin/vehicles', { body: expect.objectContaining({
    registration_number: 'TN01BB4567', vehicle_type: 'mini_truck', make: 'Ashok Leyland', model: 'Dost',
    year: 2025, odometer_km: 12000, partner_id: 'partner-1',
  }) }));

  fireEvent.press(view.getByText('Add service'));
  fireEvent.changeText(view.getByTestId('fleet-service-type'), 'Oil change');
  fireEvent.changeText(view.getByTestId('fleet-service-cost'), '1250');
  fireEvent.press(view.getByTestId('save-maintenance-vehicle-1'));
  await waitFor(() => expect(api).toHaveBeenCalledWith('/admin/vehicles/vehicle-1/maintenance', { body: expect.objectContaining({
    service_type: 'Oil change', odometer_km: 12000, cost_paise: 125000,
  }) }));
});

test('admin can mark a managed vehicle unavailable and sees status update failures', async () => {
  const view = render(<AdminFleet />);
  fireEvent.press(view.getByTestId('fleet-status-vehicle-1-maintenance'));
  await waitFor(() => expect(api).toHaveBeenCalledWith('/admin/vehicles/vehicle-1', {
    method: 'PATCH', body: {status: 'maintenance'},
  }));
  (api as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  fireEvent.press(view.getByTestId('fleet-status-vehicle-1-inactive'));
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.any(String), 'error'));
});

test('settlements are recorded for the linked delivery partner with a UTR', async () => {
  const view = render(<AdminFleet />);
  fireEvent.press(view.getByText('Payment settlements (1)'));
  expect(view.getByText(/XXXX9012/)).toBeTruthy();
  fireEvent.changeText(view.getByTestId('settlement-utr-order-1'), 'ABC123456');
  fireEvent.press(view.getByTestId('settle-order-order-1'));
  await waitFor(() => expect(api).toHaveBeenCalledWith('/admin/orders/order-1/settle', { body: { utr: 'ABC123456' } }));
});

test('maintenance history is displayed in service-date order', () => {
  const withHistory = {
    ...data,
    vehicles: [{
      ...data.vehicles[0],
      maintenance_logs: [
        { maintenance_id: 'older', service_type: 'Brake check', service_date: '2026-02-01', odometer_km: 8000, cost_paise: 0 },
        { maintenance_id: 'newer', service_type: 'Oil change', service_date: '2026-11-01', odometer_km: 12000, cost_paise: 0, next_service_due_km: 18000, notes: 'Filter replaced' },
      ],
    }],
  };
  (useQuery as jest.Mock).mockReturnValue({ data: withHistory, isLoading: false, isRefetching: false });
  const view = render(<AdminFleet />);
  const serviceRows = view.getAllByText(/(Oil change|Brake check) · 2026-/)
    .map((node) => Array.isArray(node.props.children) ? node.props.children.join('') : node.props.children);
  expect(serviceRows).toEqual(['Oil change · 2026-11-01', 'Brake check · 2026-02-01']);
  expect(view.getByText('Filter replaced')).toBeTruthy();
  expect(view.getByText(/Next service at 18,000 km/)).toBeTruthy();
});

test('non-admin users cannot view or request fleet records', () => {
  (useAuth as jest.Mock).mockReturnValue({ user: { role: 'customer' } });
  const view = render(<AdminFleet />);
  expect(view.getByText('Administrator access is required.')).toBeTruthy();
  expect((useQuery as jest.Mock).mock.calls[0][0].enabled).toBe(false);
  expect(api).not.toHaveBeenCalled();
});

test('inventory rejects failed writes and creates an unassigned vehicle', async () => {
  const view = render(<AdminFleet />);
  fireEvent.changeText(view.getByTestId('fleet-registration'), 'TN01CC7890');
  fireEvent.changeText(view.getByTestId('fleet-make'), 'Tata');
  fireEvent.changeText(view.getByTestId('fleet-model'), 'Ace');
  fireEvent.press(view.getByText('Unassigned'));
  (api as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  fireEvent.press(view.getByTestId('add-fleet-vehicle'));
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.any(String), 'error'));

  (api as jest.Mock).mockResolvedValueOnce({});
  fireEvent.press(view.getByTestId('add-fleet-vehicle'));
  await waitFor(() => expect(api).toHaveBeenLastCalledWith('/admin/vehicles', {body: expect.objectContaining({partner_id: null})}));
});

test('maintenance and settlement write failures are surfaced', async () => {
  const view = render(<AdminFleet />);
  fireEvent.press(view.getByText('Add service'));
  fireEvent.press(view.getByText('Close form'));
  fireEvent.press(view.getByText('Add service'));
  fireEvent.changeText(view.getByTestId('fleet-service-type'), 'Oil change');
  fireEvent.changeText(view.getByTestId('fleet-service-date'), '2026-11-30');
  fireEvent.changeText(view.getByTestId('fleet-service-odometer'), '12500');
  fireEvent.changeText(view.getByTestId('fleet-service-cost'), '100');
  (api as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  fireEvent.press(view.getByTestId('save-maintenance-vehicle-1'));
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.any(String), 'error'));

  fireEvent.changeText(view.getByTestId('fleet-next-service'), '18000');
  fireEvent.changeText(view.getByTestId('fleet-service-notes'), 'Filter replaced');
  (api as jest.Mock).mockResolvedValueOnce({});
  fireEvent.press(view.getByTestId('save-maintenance-vehicle-1'));
  await waitFor(() => expect(api).toHaveBeenCalledWith('/admin/vehicles/vehicle-1/maintenance', {body: expect.objectContaining({
    next_service_due_km: 18000, notes: 'Filter replaced',
  })}));
  expect(mockToast).toHaveBeenCalledWith('Maintenance record added', 'success');

  fireEvent.press(view.getByText('Payment settlements (1)'));
  fireEvent.changeText(view.getByTestId('settlement-utr-order-1'), 'ABC123456');
  (api as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  fireEvent.press(view.getByTestId('settle-order-order-1'));
  await waitFor(() => expect(mockToast).toHaveBeenCalledWith(expect.any(String), 'error'));
});

test('settlements clearly report when no payout destination is on file', () => {
  (useQuery as jest.Mock).mockReturnValue({data: {
    ...data, partners: [], settlements: [{...data.settlements[0], partner_id: 'missing', partner_name: 'Unlinked partner'}],
  }, isLoading: false, isRefetching: false});
  const view = render(<AdminFleet />);
  fireEvent.press(view.getByText('Payment settlements (1)'));
  expect(view.getByText('Unlinked partner')).toBeTruthy();
  expect(view.getByText('Transfer destination: No bank or UPI details on file')).toBeTruthy();
  fireEvent.press(view.getByTestId('settle-order-order-1'));
  expect(api).not.toHaveBeenCalled();
});
