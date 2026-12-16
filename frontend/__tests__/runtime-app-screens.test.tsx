import React from 'react';
import {act, fireEvent, render, waitFor} from '@testing-library/react-native';
import {Linking, Modal} from 'react-native';
import PartnerRegister from '../app/partner-register';
import Profile from '../app/(tabs)/profile';
import Orders from '../app/(tabs)/orders';
import Deployment from '../app/deployment';
import BookLocations from '../app/book/index';
import BookItems from '../app/book/items';
import BookReview from '../app/book/review';
import Login from '../app/login';
import Onboarding from '../app/onboarding';
import {api} from '../src/api';
import {useAuth} from '../src/auth';
import {useBooking, toPayload} from '../src/booking';
import {useCatalog} from '../src/components/invoice-card';
import {useRouter} from '../src/router';
import {useQuery, useQueryClient} from '@tanstack/react-query';
import {ENVIRONMENTS, setEnv} from '../src/env';

const mockToast = jest.fn();
const mockUpdate = jest.fn();
const mockPush = jest.fn();
const mockReplace = jest.fn();
const mockBack = jest.fn();
const mockDismissAll = jest.fn();
const mockInvalidate = jest.fn();
const draft = {
  pickup_address: '', pickup_city: '', pickup_state: 'Tamil Nadu', pickup_floor: 0,
  drop_address: '', drop_city: '', drop_state: 'Tamil Nadu', drop_floor: 0,
  lift_available: true, extra_stops: [], distance_km: '', move_date: '', time_slot: 'Morning',
  service_category: 'home_shifting', service_type: 'shift_only', items: {sofa: 0}, vehicle_key: null,
  hours: null, helpers: null, coupon_code: '', tip: 0, customer_gstin: '',
};
const catalog = {
  categories: [{key: 'home_shifting', name: 'Home shifting'}],
  vehicles: [{key: 'mini_truck', name: 'Mini truck', icon: 'truck', max_kg: 500}],
  items: [{key: 'sofa', name: 'Sofa', size: 'heavy', weight: 40, icon: 'sofa'}],
  states: ['Tamil Nadu', 'Kerala'], time_slots: ['Morning', 'Evening'], stop_charge: 100,
  coupons: [{code: 'MOVE10', desc: 'Ten percent'}],
  supplier: {name: 'LuggEase', address: 'India', gstin: 'GST', pan: 'PAN', bank: {bank_name: 'Bank', account_name: 'LuggEase', account_number: '123', ifsc: 'IFSC', branch: 'City'}},
  commission_rate: 5, payment_configuration: {enabled: true},
};
const quote = {
  vehicle: {key: 'mini_truck', name: 'Mini truck', icon: 'truck', max_kg: 500, estimate: 2000},
  vehicle_options: [{key: 'mini_truck', name: 'Mini truck', icon: 'truck', max_kg: 500, estimate: 2000}],
  total_weight_kg: 40, distance_km: 12, extra_stops: [], helpers: 1, recommended_helpers: 1,
  min_helpers: 0, labour_billable: true, service_type: 'pack_and_shift', hours: 2,
  recommended_hours: 2, min_hours: 1, coupon_code: 'MOVE10', coupon_message: 'Applied',
  discount: 100, tip: 0, delivery_estimate: null, partner_payout: 1900, commission_rate: 5,
  platform_commission: 100, gst: {total: 100}, grand_total: 2000,
};

jest.mock('../src/api', () => ({api: jest.fn()}));
jest.mock('../src/auth', () => ({useAuth: jest.fn()}));
jest.mock('../src/booking', () => ({useBooking: jest.fn(), toPayload: jest.fn(() => ({pickup_address: 'A', drop_address: 'B'}))}));
jest.mock('../src/router', () => ({useRouter: jest.fn()}));
jest.mock('../src/components/invoice-card', () => ({
  useCatalog: jest.fn(), InvoiceCard: () => null,
}));
jest.mock('../src/components/brand-icon', () => ({BrandIcon: () => null}));
jest.mock('../src/components/linear-gradient', () => ({LinearGradient: () => null}));
jest.mock('../src/components/shipment-map', () => ({ShipmentMap: () => null}));
jest.mock('../src/components/shipment-tracking', () => ({ShipmentTracking: () => null}));
jest.mock('../src/components/login-role-selector', () => ({
  LoginRoleSelector: ({onChange}: {onChange: (role: 'customer' | 'partner') => void}) => {
    const R = jest.requireActual('react');
    const N = jest.requireActual('react-native');
    return R.createElement(N.Pressable, {testID: 'login-role-partner', onPress: () => onChange('partner')});
  },
}));
jest.mock('../src/components/agreement-review', () => ({
  AgreementReview: ({onReady}: {onReady: (id: string) => void}) => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const R = require('react');
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const N = require('react-native');
    return R.createElement(N.Pressable, {testID: 'agreement-ready', onPress: () => onReady('agreement-1')});
  },
}));
jest.mock('@react-native-vector-icons/material-design-icons/static', () => ({MaterialDesignIcons: () => null}));
jest.mock('@tanstack/react-query', () => ({useQuery: jest.fn(), useQueryClient: jest.fn()}));
jest.mock('react-native-safe-area-context', () => ({useSafeAreaInsets: () => ({top: 2, bottom: 3})}));
jest.mock('react-native-keyboard-controller', () => ({
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  KeyboardAwareScrollView: require('react-native').ScrollView,
}));
jest.mock('../src/components/ui', () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const R = require('react');
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const N = require('react-native');
  const PressButton = (p: any) => R.createElement(N.Pressable, {testID: p.testID ?? p.title, onPress: p.onPress, disabled: !!(p.disabled || p.loading)}, R.createElement(N.Text, null, p.title));
  const InputControl = (p: any) => R.createElement(N.TextInput, {...p, accessibilityLabel: p.label});
  return {
    Button: PressButton, Input: InputControl, Icon: () => null, Card: N.View, Row: (p: any) => R.createElement(N.Text, {testID: p.testID}, `${p.label}: ${p.value}`),
    ScreenHeader: (p: any) => R.createElement(N.Pressable, {testID: p.testID, onPress: p.onBack}, R.createElement(N.Text, null, p.title)),
    SectionTitle: (p: any) => R.createElement(N.Text, null, p.children),
    Stepper: (p: any) => R.createElement(N.Pressable, {testID: p.testID, onPress: () => p.onChange(p.value + (p.step ?? 1))}, R.createElement(N.Text, null, String(p.value))),
    inr: (value: number) => String(value),
    useToast: () => mockToast, space: {xs: 4, sm: 8, md: 12, lg: 16, xl: 24}, radius: {md: 12, lg: 20, pill: 999},
  };
});

const partnerUser: any = {user_id: 'p1', name: 'Partner', role: 'partner'};
beforeEach(() => {
  jest.clearAllMocks();
  Object.assign(draft, {
    pickup_address: '', pickup_city: '', pickup_state: 'Tamil Nadu', pickup_floor: 0,
    drop_address: '', drop_city: '', drop_state: 'Tamil Nadu', drop_floor: 0,
    lift_available: true, extra_stops: [], distance_km: '', move_date: '', time_slot: 'Morning',
    service_category: 'home_shifting', service_type: 'shift_only', items: {sofa: 0}, vehicle_key: null,
    hours: null, helpers: null, coupon_code: '', tip: 0, customer_gstin: '',
  });
  mockUpdate.mockImplementation((patch) => Object.assign(draft, patch));
  (useAuth as jest.Mock).mockReturnValue({user: partnerUser, setUser: jest.fn(), logout: jest.fn()});
  (useCatalog as jest.Mock).mockReturnValue({data: catalog});
  (useRouter as jest.Mock).mockReturnValue({push: mockPush, replace: mockReplace, back: mockBack, dismissAll: mockDismissAll});
  (useBooking as jest.Mock).mockReturnValue({draft, update: mockUpdate, reset: jest.fn()});
  (useQuery as jest.Mock).mockImplementation((options: any) => ({
    data: options.queryKey?.[0] === 'quote' ? quote : {users: []},
    isLoading: false, isFetching: false, refetch: jest.fn(),
  }));
  (useQueryClient as jest.Mock).mockReturnValue({invalidateQueries: mockInvalidate});
  (api as jest.Mock).mockResolvedValue({user_id: 'p1', role: 'partner'});
});

const change = (view: ReturnType<typeof render>, id: string, value: string) => fireEvent.changeText(view.getByTestId(id), value);

test('partner registration validates required payout fields, normalizes inputs, and submits profile', async () => {
  const view = render(<PartnerRegister />);
  await act(async () => fireEvent.press(view.getByTestId('partner-submit-button')));
  expect(mockToast).toHaveBeenCalledWith('Please fill all required fields', 'error');
  change(view, 'partner-name-input', 'Taylor');
  change(view, 'partner-phone-input', '9876543210');
  change(view, 'partner-city-input', 'Coimbatore');
  change(view, 'partner-id-input', 'ABCD');
  change(view, 'partner-vehicle-number-input', 'TN 01 AB 1234');
  change(view, 'partner-license-input', 'DL-1');
  change(view, 'partner-bank-account-input', 'abc123456');
  await act(async () => fireEvent.press(view.getByTestId('partner-submit-button')));
  expect(mockToast).toHaveBeenCalledWith('Account number must be 9 to 18 digits', 'error');
  change(view, 'partner-bank-account-input', '123456789');
  change(view, 'partner-bank-ifsc-input', 'sbin0001234');
  expect(view.getByTestId('partner-bank-ifsc-input').props.value).toBe('SBIN0001234');
  fireEvent.press(view.getByTestId('partner-bank-show-toggle'));
  expect(view.getByText('Hide account number')).toBeTruthy();
  await act(async () => fireEvent.press(view.getByTestId('partner-submit-button')));
  await waitFor(() => expect(api).toHaveBeenCalledWith('/partner/profile', {body: expect.objectContaining({bank_account_number: '123456789', bank_ifsc: 'SBIN0001234'})}));
  expect(mockToast).toHaveBeenCalledWith('Submitted for admin approval', 'success');
  fireEvent.press(view.getByTestId('vehicle-option-mini_truck'));
});

test('partner form allows editing an existing profile and reports API failures', async () => {
  (useAuth as jest.Mock).mockReturnValue({user: {...partnerUser, partner_profile: {full_name: 'Sam', phone: '123', city: 'Town', vehicle_number: 'TN1', license_number: 'DL', id_proof: 'ID'}}});
  (api as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  const view = render(<PartnerRegister />);
  fireEvent.press(view.getByTestId('partner-register'));
  expect(view.getByText('Update & resubmit')).toBeTruthy();
  await act(async () => fireEvent.press(view.getByTestId('partner-submit-button')));
  expect(mockToast).toHaveBeenCalledWith('Unable to connect. Check your internet connection and try again.', 'error');
  expect(mockReplace).not.toHaveBeenCalled();
});

test('partner profile edits validate IFSC and return to the dashboard after success', async () => {
  const setUser = jest.fn();
  (useAuth as jest.Mock).mockReturnValue({
    user: {user_id: 'p1', role: 'partner', partner_profile: {
      full_name: 'Sam', phone: '123', city: 'Town', vehicle_number: 'TN1', license_number: 'DL', id_proof: 'ID',
    }},
    setUser, logout: jest.fn(),
  });
  const view = render(<PartnerRegister />);
  change(view, 'partner-bank-ifsc-input', 'bad');
  await act(async () => fireEvent.press(view.getByTestId('partner-submit-button')));
  expect(mockToast).toHaveBeenCalledWith('Enter a valid 11-character IFSC (e.g. SBIN0001234)', 'error');
  change(view, 'partner-bank-ifsc-input', 'sbin0001234');
  await act(async () => fireEvent.press(view.getByTestId('partner-submit-button')));
  expect(setUser).toHaveBeenCalled();
  expect(mockReplace).toHaveBeenCalledWith('/(tabs)');
});

test('profile renders partner and billing details, navigates to edit and logs out', async () => {
  (useAuth as jest.Mock).mockReturnValue({
    user: {name: 'Parker', email: 'p@example.test', role: 'partner', partner_status: 'approved', partner_profile: {vehicle_type: 'mini_truck', vehicle_number: 'TN-1', city: 'City', phone: '123', bank_account_number: '987654', bank_ifsc: 'IFSC', bank_name: 'Bank'}},
    logout: jest.fn(),
  });
  const view = render(<Profile />);
  expect(view.getByTestId('profile-role').props.children).toBe('Delivery Partner');
  expect(view.getByTestId('profile-bank').props.children).toContain('Bank XXXX7654');
  fireEvent.press(view.getByTestId('profile-edit-partner-button'));
  expect(mockPush).toHaveBeenCalledWith('/partner-register');
  await act(async () => fireEvent.press(view.getByTestId('logout-button')));
});

test('orders screen filters the customer order list by status',()=>{
  (useAuth as jest.Mock).mockReturnValue({user:{user_id:'customer',role:'customer'},refresh:jest.fn()});
  (useQuery as jest.Mock).mockImplementation(()=>({data:[],isLoading:false,isError:false,isRefetching:false,refetch:jest.fn()}));
  const view=render(<Orders/>);
  fireEvent.press(view.getByTestId('orders-filter-delivered'));
  fireEvent.press(view.getByTestId('orders-filter-cancelled'));
  expect(view.getByTestId('orders-empty-state')).toBeTruthy();
});

test('environment settings probe endpoints, switch environments and seed test users', async () => {
  const fetchMock = jest.fn().mockResolvedValue({ok: true, json: async () => ({ms: 2, version: '1', env: 'qa', database: 'ok', payments: 'test'})});
  global.fetch = fetchMock as typeof fetch;
  const logout = jest.fn().mockResolvedValue(undefined);
  (useAuth as jest.Mock).mockReturnValue({user: {role: 'admin'}, logout});
  let healthQuery: any;
  (useQuery as jest.Mock).mockImplementation((options: any) => {
    healthQuery = options;
    return {data: [{ok: true, ms: 1}, {ok: false, ms: 2}], isLoading: false, refetch: jest.fn()};
  });
  (api as jest.Mock).mockResolvedValue({users: [{email: 'demo@example.test', role: 'customer'}]});
  const qaUrl = ENVIRONMENTS[1].url;
  ENVIRONMENTS[1].url = 'https://qa.example.test';
  const view = render(<Deployment />);
  fireEvent.press(view.getByTestId('deployment'));
  fireEvent.press(view.getByTestId('env-refresh-button'));
  await act(async () => { await healthQuery.queryFn(); });
  expect(fetchMock).toHaveBeenCalledWith(`${ENVIRONMENTS[0].url}/api/system/info`);
  fetchMock.mockRejectedValueOnce(new Error('offline'));
  await act(async () => { const result = await healthQuery.queryFn(); expect(result[0].ok).toBe(false); });
  await act(async () => fireEvent.press(view.getByTestId('env-card-qa')));
  expect(logout).toHaveBeenCalled();
  expect(mockToast).toHaveBeenCalledWith(expect.stringContaining('Switched to QA'), 'info');
  await act(async () => fireEvent.press(view.getByTestId('seed-test-users-button')));
  expect(api).toHaveBeenCalledWith('/admin/seed-test-users', {method: 'POST'});
  expect(view.getByText(/demo@example\.test/)).toBeTruthy();
  expect(view.getByTestId('env-status-qa')).toBeTruthy();
  ENVIRONMENTS[1].url = qaUrl;
  await setEnv('development');
});

test('address screen validates, supports date and state selection, stops and route calculation', async () => {
  const view = render(<BookLocations />);
  fireEvent.press(view.getByTestId('locations-continue-button'));
  expect(mockPush).not.toHaveBeenCalled();
  await act(async () => fireEvent.press(view.getByTestId('auto-distance-button')));
  expect(mockToast).toHaveBeenCalledWith('Enter both addresses first', 'error');
  change(view, 'pickup-address-input', '12 First Road');
  change(view, 'pickup-city-input', 'Coimbatore');
  change(view, 'drop-address-input', '8 Second Road');
  change(view, 'drop-city-input', 'Chennai');
  change(view, 'distance-input', '120km');
  expect(mockUpdate).toHaveBeenCalledWith({distance_km: '120'});
  view.rerender(<BookLocations />);
  fireEvent.press(view.getByTestId('locations-continue-button'));
  expect(mockPush).toHaveBeenCalledWith('/book/items');
  fireEvent.press(view.getByTestId('pickup-state-select'));
  fireEvent.press(view.getByTestId('state-option-Kerala'));
  fireEvent.press(view.getByTestId('pickup-state-select'));
  fireEvent(view.UNSAFE_getByType(Modal), 'requestClose');
  fireEvent.press(view.getByTestId('pickup-state-select'));
  fireEvent.press(view.getByTestId('state-picker-backdrop'));
  fireEvent.press(view.getByTestId('drop-state-select'));
  fireEvent.press(view.getByTestId('state-option-Kerala'));
  fireEvent.press(view.getByTestId('pickup-floor-stepper'));
  fireEvent.press(view.getByTestId('drop-floor-stepper'));
  fireEvent(view.getByTestId('lift-switch'), 'valueChange', false);
  fireEvent.press(view.getByTestId('add-stop-button'));
  view.rerender(<BookLocations />);
  fireEvent.changeText(view.getByTestId('extra-stop-input-0'), 'Second address');
  fireEvent.press(view.getByTestId('remove-stop-0'));
  fireEvent.press(view.getAllByTestId(/^move-date-/)[0]);
  fireEvent.press(view.getByTestId('time-slot-Evening'));
  (api as jest.Mock).mockResolvedValueOnce({distance_km: 120});
  await act(async () => fireEvent.press(view.getByTestId('auto-distance-button')));
  expect(api).toHaveBeenCalledWith('/geo/distance', {body: expect.objectContaining({pickup: expect.stringContaining('12 First Road, Kerala')})});
});

test('booking route and quote failures return safely and confirmation reports backend errors', async () => {
  Object.assign(draft, {pickup_address: '12 First Road', drop_address: '8 Second Road'});
  (api as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  const locations = render(<BookLocations />);
  await act(async () => fireEvent.press(locations.getByTestId('auto-distance-button')));
  expect(mockToast).toHaveBeenCalledWith('Unable to connect. Check your internet connection and try again.', 'error');
  locations.unmount();

  (useQuery as jest.Mock).mockReturnValue({data: undefined, isLoading: false, error: new Error('quote unavailable'), isFetching: false});
  const failedQuote = render(<BookReview />);
  expect(failedQuote.getByTestId('quote-error').props.children).toBe('We couldn’t complete that action. Please try again. If it keeps happening, contact support.');
  fireEvent.press(failedQuote.getByText('Go back'));
  expect(mockBack).toHaveBeenCalled();
  failedQuote.unmount();

  (useQuery as jest.Mock).mockReturnValue({data: quote, isLoading: false, error: null, isFetching: false});
  (api as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  const review = render(<BookReview />);
  fireEvent.press(review.getByTestId('agreement-ready'));
  await act(async () => fireEvent.press(review.getByTestId('confirm-booking-button')));
  expect(mockToast).toHaveBeenLastCalledWith('Unable to connect. Check your internet connection and try again.', 'error');
});

test('quote review supports coupon removal, labor controls, and delivery estimates while refreshing', async () => {
  draft.coupon_code = 'MOVE10';
  const estimateQuote = {
    ...quote,
    extra_stops: ['Second address'],
    delivery_estimate: {expected_delivery_at: '2026-12-20T05:00:00Z', note: 'Traffic dependent'},
  };
  (useQuery as jest.Mock).mockReturnValue({data: estimateQuote, isLoading: false, isFetching: true, error: null});
  const view = render(<BookReview />);
  expect(view.getByText('Updating price…')).toBeTruthy();
  expect(view.getByText(/1 extra stop/)).toBeTruthy();
  expect(view.getByText('Traffic dependent Estimates are subject to road and vehicle restrictions.')).toBeTruthy();
  fireEvent.press(view.getByTestId('helpers-stepper'));
  fireEvent.press(view.getByTestId('hours-stepper'));
  fireEvent.press(view.getByTestId('coupon-remove-button'));
  expect(mockUpdate).toHaveBeenCalledWith({coupon_code: ''});
  const query = (useQuery as jest.Mock).mock.calls.map(([options])=>options).find(options=>options.queryKey?.[0]==='quote');
  await act(async()=>{await query.queryFn();});
  expect(query.placeholderData(quote)).toBe(quote);
});

test('item selection changes tier, updates quantity, and gates continuation', () => {
  const view = render(<BookItems />);
  fireEvent.press(view.getByTestId('service-pack_and_shift'));
  expect(view.getByText('Add items to continue')).toBeTruthy();
  fireEvent.press(view.getByTestId('items-continue-button'));
  fireEvent.press(view.getByTestId('item-sofa'));
  expect(mockUpdate).toHaveBeenCalledWith(expect.objectContaining({items: expect.objectContaining({sofa: 1}), hours: null, vehicle_key: null, helpers: null}));
  view.rerender(<BookItems />);
  expect(view.getByTestId('items-summary').props.children).toContain('item(s)');
  fireEvent.press(view.getByTestId('items-continue-button'));
  expect(mockPush).toHaveBeenCalledWith('/book/review');
});

test('quote review supports vehicle, coupon, tip, agreement and order confirmation paths', async () => {
  const view = render(<BookReview />);
  fireEvent.press(view.getByTestId('vehicle-choice-mini_truck'));
  fireEvent.changeText(view.getByTestId('coupon-input'), 'move10');
  fireEvent.press(view.getByTestId('coupon-apply-button'));
  fireEvent.press(view.getByTestId('coupon-suggestion-MOVE10'));
  fireEvent.press(view.getByTestId('tip-100'));
  fireEvent.changeText(view.getByTestId('customer-gstin-input'), '29abc');
  expect(toPayload).toHaveBeenCalled();
  fireEvent.press(view.getByTestId('agreement-ready'));
  (api as jest.Mock).mockResolvedValueOnce({order_id: 'O-2'});
  await act(async () => fireEvent.press(view.getByTestId('confirm-booking-button')));
  expect(mockDismissAll).toHaveBeenCalled();
  expect(mockPush).toHaveBeenCalledWith('/order/O-2');
});

test('login validates credentials, handles verification, and recovers from auth failures', async () => {
  const setEntryRole = jest.fn();
  const loginEmail = jest.fn().mockRejectedValue(Object.assign(new Error('Verify your email'), {code: 'auth/email-not-verified'}));
  const resendVerification = jest.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue(undefined);
  const completeVerification = jest.fn().mockResolvedValue(undefined);
  const logout = jest.fn().mockResolvedValue(undefined);
  (useAuth as jest.Mock).mockReturnValue({
    entryRole: 'customer', setEntryRole, loginEmail, registerEmail: jest.fn(), loginGoogle: jest.fn(),
    resetPassword: jest.fn().mockResolvedValue(undefined), resendVerification, completeVerification, logout,
  });
  const view = render(<Login />);
  await act(async () => fireEvent.press(view.getByTestId('auth-submit-button')));
  expect(view.getByTestId('auth-error').props.children).toBe('Please fill all fields');
  fireEvent.press(view.getByText('Show password'));
  expect(view.getByText('Hide password')).toBeTruthy();
  change(view, 'auth-email-input', 'user@example.test');
  change(view, 'auth-password-input', 'password');
  fireEvent.press(view.getByTestId('login-role-partner'));
  await act(async () => fireEvent.press(view.getByTestId('auth-submit-button')));
  expect(loginEmail).toHaveBeenCalledWith('user@example.test', 'password');
  expect(view.getByText('Open the verification link in your email, then continue.')).toBeTruthy();
  await act(async () => fireEvent.press(view.getByText('Resend verification email')));
  expect(view.getByText('Unable to connect. Check your internet connection and try again.')).toBeTruthy();
  await act(async () => fireEvent.press(view.getByText('Resend verification email')));
  expect(view.getByText('Verification email sent.')).toBeTruthy();
  await act(async () => fireEvent.press(view.getByText('Continue after verification')));
  expect(completeVerification).toHaveBeenCalled();
  await act(async () => fireEvent.press(view.getByText('Back to sign in')));
  expect(logout).toHaveBeenCalled();
  expect(setEntryRole).toHaveBeenCalledWith('partner');
});

test('registration, password reset, Google errors, and policy links are actionable', async () => {
  const registerEmail = jest.fn().mockResolvedValue(undefined);
  const loginGoogle = jest.fn().mockRejectedValue(new Error('Google is unavailable'));
  const resetPassword = jest.fn().mockResolvedValue(undefined);
  (useAuth as jest.Mock).mockReturnValue({
    entryRole: 'customer', setEntryRole: jest.fn(), loginEmail: jest.fn(), registerEmail, loginGoogle,
    resetPassword, resendVerification: jest.fn(), completeVerification: jest.fn(), logout: jest.fn(),
  });
  const openURL = jest.spyOn(Linking, 'openURL').mockResolvedValue(undefined);
  const view = render(<Login />);
  fireEvent.press(view.getByTestId('auth-mode-register'));
  await act(async () => fireEvent.press(view.getByTestId('auth-submit-button')));
  expect(view.getByTestId('auth-error').props.children).toBe('Please fill all fields');
  change(view, 'register-name-input', 'Taylor');
  change(view, 'auth-email-input', 'taylor@example.test');
  change(view, 'auth-password-input', 'password123');
  await act(async () => fireEvent.press(view.getByTestId('auth-submit-button')));
  expect(registerEmail).toHaveBeenCalledWith('Taylor', 'taylor@example.test', 'password123');
  expect(view.getByText('Open the verification link in your email, then continue.')).toBeTruthy();
  await act(async () => fireEvent.press(view.getByText('Back to sign in')));
  await act(async () => fireEvent.press(view.getByText('Forgot password?')));
  expect(resetPassword).toHaveBeenCalledWith('taylor@example.test');
  await act(async () => fireEvent.press(view.getByTestId('google-login-button')));
  expect(view.getByTestId('auth-error').props.children).toBe('Google sign-in is temporarily unavailable. Please try again.');
  fireEvent.press(view.getByText('Terms of Use'));
  expect(openURL).toHaveBeenCalledWith('https://luggease.innovease-ai.in/terms.html');
  openURL.mockRestore();
});

test('onboarding validates phone numbers and handles role assignment outcomes', async () => {
  const setEntryRole = jest.fn();
  const setRole = jest.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValue(undefined);
  const logout = jest.fn();
  (useAuth as jest.Mock).mockReturnValue({
    user: {name: 'Taylor User'}, entryRole: 'admin', setEntryRole, setRole, logout,
  });
  const view = render(<Onboarding />);
  expect(view.getByText(/no assigned Admin access/)).toBeTruthy();
  change(view, 'onboarding-phone-input', '123');
  await act(async () => fireEvent.press(view.getByTestId('onboarding-continue-button')));
  expect(mockToast).toHaveBeenCalledWith('Enter a valid 10-digit mobile number', 'error');
  change(view, 'onboarding-phone-input', '+1 (987) 654-3210');
  fireEvent.press(view.getByTestId('role-option-partner'));
  await act(async () => fireEvent.press(view.getByTestId('onboarding-continue-button')));
  expect(mockToast).toHaveBeenLastCalledWith('Unable to connect. Check your internet connection and try again.', 'error');
  await act(async () => fireEvent.press(view.getByTestId('onboarding-continue-button')));
  expect(setEntryRole).toHaveBeenCalledWith('partner');
  expect(setRole).toHaveBeenLastCalledWith('partner', '9876543210');
  fireEvent.press(view.getByTestId('onboarding-logout-button'));
  expect(logout).toHaveBeenCalled();
});

test('test-user creation failures are surfaced to administrators', async () => {
  (useAuth as jest.Mock).mockReturnValue({user: {role: 'admin'}, logout: jest.fn()});
  (api as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  const view = render(<Deployment />);
  await act(async () => fireEvent.press(view.getByTestId('seed-test-users-button')));
  expect(mockToast).toHaveBeenCalledWith('Unable to connect. Check your internet connection and try again.', 'error');
});
