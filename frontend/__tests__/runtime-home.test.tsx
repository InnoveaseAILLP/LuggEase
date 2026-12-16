import React from 'react';
import {act, fireEvent, render} from '@testing-library/react-native';
import {RefreshControl} from 'react-native';
import Home from '../app/(tabs)/index';
import {AdminHome} from '../src/components/home-admin';
import {CustomerHome} from '../src/components/home-customer';
import {PartnerHome} from '../src/components/home-partner';
import {useAuth} from '../src/auth';
import {useBooking} from '../src/booking';
import {useRouter} from '../src/router';
import {useCatalog} from '../src/components/invoice-card';
import {api} from '../src/api';
import {useQuery, useQueryClient} from '@tanstack/react-query';

const mockPush = jest.fn();
const mockReset = jest.fn();
const mockToast = jest.fn();
const mockInvalidate = jest.fn().mockResolvedValue(undefined);
const mockQueryData: Record<string, any> = {};
const categoryCatalog = {
  categories: [
    {key: 'home_shifting', name: 'Home moving', desc: 'Home', icon: 'home'},
    {key: 'parcel', name: 'Parcel', desc: 'Small', icon: 'package'},
  ],
  vehicles: [{key: 'mini_truck', name: 'Mini truck'}],
};
const order = {
  order_id: 'JOB-1', status: 'paid', pickup_address: 'A', drop_address: 'B', is_test: false,
  quote: {items: [{qty: 1}], vehicle: {icon: 'truck', name: 'Truck'}, distance_km: 4, total_weight_kg: 20, service_type: 'shift_only', partner_payout: 950, grand_total: 1000},
};

jest.mock('../src/auth', () => ({useAuth: jest.fn()}));
jest.mock('../src/booking', () => ({useBooking: jest.fn()}));
jest.mock('../src/router', () => ({useRouter: jest.fn()}));
jest.mock('../src/components/invoice-card', () => ({useCatalog: jest.fn()}));
jest.mock('../src/api', () => ({api: jest.fn()}));
jest.mock('@tanstack/react-query', () => ({useQuery: jest.fn(), useQueryClient: jest.fn()}));
jest.mock('react-native-safe-area-context', () => ({useSafeAreaInsets: () => ({top: 2, bottom: 3})}));
jest.mock('../src/components/brand-icon', () => ({BrandIcon: () => null}));
jest.mock('../src/components/linear-gradient', () => ({LinearGradient: () => null}));
jest.mock('@react-native-vector-icons/material-design-icons/static', () => ({MaterialDesignIcons: () => null}));
jest.mock('react-native-reanimated', () => {
  const N = jest.requireActual('react-native');
  const animation = {duration: () => animation, delay: () => animation};
  return {__esModule: true, default: {View: N.View}, FadeInDown: animation};
});
jest.mock('../src/components/ui', () => {
  const R = jest.requireActual('react');
  const N = jest.requireActual('react-native');
  const Button = (p: any) => R.createElement(N.Pressable, {testID: p.testID ?? p.title, onPress: p.onPress, disabled: !!(p.disabled || p.loading)}, R.createElement(N.Text, null, p.title));
  return {
    Button, Card: N.View, Icon: () => null, StatusBadge: (p: any) => R.createElement(N.Text, null, p.status),
    inr: (n: number) => `₹${n}`, SectionTitle: (p: any) => R.createElement(N.Text, null, p.children),
    useToast: () => mockToast, radius: {md: 12, lg: 20, pill: 999}, space: {xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32, xxxl: 48},
  };
});

beforeEach(() => {
  jest.clearAllMocks();
  for (const key of Object.keys(mockQueryData)) delete mockQueryData[key];
  (useRouter as jest.Mock).mockReturnValue({push: mockPush});
  (useBooking as jest.Mock).mockReturnValue({reset: mockReset});
  (useCatalog as jest.Mock).mockReturnValue({data: categoryCatalog});
  (useQuery as jest.Mock).mockImplementation((options: any) => ({
    data: mockQueryData[options.queryKey[0]], isLoading: false, isRefetching: false, refetch: jest.fn(),
  }));
  (useQueryClient as jest.Mock).mockReturnValue({invalidateQueries: mockInvalidate});
  (api as jest.Mock).mockResolvedValue({});
});

test('tab home dispatches to customer, admin and partner dashboards', () => {
  (useAuth as jest.Mock).mockReturnValue({user: {role: 'customer'}});
  let view = render(<Home />);
  expect(view.getByText('What are we moving today?')).toBeTruthy();
  view.unmount();
  (useAuth as jest.Mock).mockReturnValue({user: {role: 'admin'}});
  view = render(<Home />);
  expect(view.getByText('Admin dashboard')).toBeTruthy();
  view.unmount();
  (useAuth as jest.Mock).mockReturnValue({user: {role: 'partner'}});
  view = render(<Home />);
  expect(view.getByText('Partner cockpit')).toBeTruthy();
});

test('customer dashboard starts different booking types, lists active orders and refreshes', async () => {
  (useAuth as jest.Mock).mockReturnValue({user: {name: 'Taylor User', role: 'customer'}});
  mockQueryData.orders = [order, {...order, order_id: 'DONE', status: 'delivered'}];
  const view = render(<CustomerHome />);
  fireEvent.press(view.getByTestId('start-booking-button'));
  expect(mockReset).toHaveBeenCalledWith(expect.objectContaining({service_category: 'home_shifting', service_type: 'pack_and_shift'}));
  fireEvent.press(view.getByTestId('category-parcel'));
  expect(mockReset).toHaveBeenLastCalledWith(expect.objectContaining({service_category: 'parcel', items: {parcel_small: 1}}));
  expect(view.getByTestId('order-card-JOB-1')).toBeTruthy();
  const refresh = view.UNSAFE_getByType(RefreshControl);
  await act(async () => refresh.props.onRefresh());
});

test('administrator dashboard displays metrics, approves/rejects applications and handles failures', async () => {
  (useAuth as jest.Mock).mockReturnValue({user: {role: 'admin'}});
  mockQueryData['admin-stats'] = {paid_orders: 2, open_orders: 1, gmv: 1000, commission_earned: 50, gst_collected: 90, pending_partners: 1};
  mockQueryData['admin-partners'] = [{
    user_id: 'P1', email: 'p@example.test', partner_profile: {full_name: 'Pat', phone: '123', city: 'Town', vehicle_type: 'mini_truck', vehicle_number: 'TN1', license_number: 'DL', id_proof: 'ID', upi_id: 'pay@bank', gstin: 'GST'},
  }];
  const view = render(<AdminHome />);
  expect(view.getByTestId('admin-stat-paid').props.children).toBe('2');
  fireEvent.press(view.getByTestId('admin-reports-button'));
  fireEvent.press(view.getByTestId('admin-fleet-button'));
  expect(mockPush).toHaveBeenCalledWith('/admin-reports');
  expect(mockPush).toHaveBeenCalledWith('/admin-fleet');
  await act(async () => fireEvent.press(view.getByTestId('approve-partner-P1')));
  expect(api).toHaveBeenCalledWith('/admin/partners/P1/decision', {body: {decision: 'approved'}});
  (api as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  await act(async () => fireEvent.press(view.getByTestId('reject-partner-P1')));
  expect(mockToast).toHaveBeenCalledWith('Unable to connect. Check your internet connection and try again.', 'error');
  const refresh = view.UNSAFE_getByType(RefreshControl);
  await act(async () => refresh.props.onRefresh());
});

test('partner dashboard handles pending applications, approved jobs and accepting a job', async () => {
  (useAuth as jest.Mock).mockReturnValue({
    user: {user_id: 'P1', name: 'Pat', role: 'partner', partner_status: 'approved', partner_profile: {full_name: 'Pat'}, rating: 4.7},
    refresh: jest.fn().mockResolvedValue(undefined),
  });
  mockQueryData.jobs = [order];
  mockQueryData.earnings = {delivered_count: 2, active_count: 1, gross_fare: 1000, commission: 50, net_earnings: 950, pending_payout: 500, tips: 25};
  const view = render(<PartnerHome />);
  expect(view.getByTestId('partner-net-earnings')).toBeTruthy();
  expect(view.getByTestId('accept-job-JOB-1')).toBeTruthy();
  await act(async () => fireEvent.press(view.getByTestId('accept-job-JOB-1')));
  expect(api).toHaveBeenCalledWith('/orders/JOB-1/accept', {method: 'POST'});
  expect(mockPush).toHaveBeenCalledWith('/order/JOB-1');
  (api as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  await act(async () => fireEvent.press(view.getByTestId('accept-job-JOB-1')));
  expect(mockToast).toHaveBeenCalledWith('Unable to connect. Check your internet connection and try again.', 'error');
  view.unmount();

  (useAuth as jest.Mock).mockReturnValue({user: {name: 'Pat', role: 'partner', partner_status: 'rejected'}, refresh: jest.fn().mockRejectedValue(new Error('offline'))});
  const pending = render(<PartnerHome />);
  expect(pending.getByText('Application rejected')).toBeTruthy();
  fireEvent.press(pending.getByTestId('edit-partner-details-button'));
  expect(mockPush).toHaveBeenLastCalledWith('/partner-register');
  await act(async () => pending.UNSAFE_getByType(RefreshControl).props.onRefresh());
});
