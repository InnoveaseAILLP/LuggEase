import React from 'react';
import {render} from '@testing-library/react-native';
import App from '../App';
import {isAdminLoginEntry} from '../src/login-entry';

let mockAuthState: any = {user: null, loading: false};
jest.mock('../src/auth', () => ({
  AuthProvider: ({children}: any) => children,
  useAuth: () => mockAuthState,
}));
jest.mock('../src/booking', () => ({BookingProvider: ({children}: any) => children}));
jest.mock('../src/login-entry', () => ({isAdminLoginEntry: jest.fn(() => false)}));
jest.mock('../src/components/ui', () => ({
  ToastProvider: ({children}: any) => children,
  Icon: () => null,
}));
jest.mock('../src/components/error-boundary', () => ({ErrorBoundary: ({children}: any) => children}));
jest.mock('@tanstack/react-query', () => ({
  ...jest.requireActual('@tanstack/react-query'),
  QueryClientProvider: ({children}: any) => children,
}));
jest.mock('@react-navigation/native', () => ({
  NavigationContainer: ({children}: any) => children,
}));
jest.mock('@react-navigation/native-stack', () => ({
  createNativeStackNavigator: () => ({
    Navigator: ({children}: any) => jest.requireActual('react').createElement(jest.requireActual('react-native').View, null, children),
    Screen: ({component: Component, options}: any) => {
      options?.tabBarIcon?.({color: '#000', size: 20});
      return jest.requireActual('react').createElement(Component);
    },
  }),
}));
jest.mock('@react-navigation/bottom-tabs', () => ({
  createBottomTabNavigator: () => ({
    Navigator: ({children}: any) => jest.requireActual('react').createElement(jest.requireActual('react-native').View, null, children),
    Screen: ({component: Component, options}: any) => {
      options?.tabBarIcon?.({color: '#000', size: 20});
      return jest.requireActual('react').createElement(Component);
    },
  }),
}));
jest.mock('react-native-safe-area-context', () => ({SafeAreaProvider: ({children}: any) => children}));
jest.mock('react-native-gesture-handler', () => ({GestureHandlerRootView: ({children}: any) => children}));
jest.mock('react-native-keyboard-controller', () => ({KeyboardProvider: ({children}: any) => children}));
jest.mock('../app/login', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'login route'));
jest.mock('../app/admin-account-required', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'admin barrier'));
jest.mock('../app/onboarding', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'onboarding route'));
jest.mock('../app/partner-register', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'partner form'));
jest.mock('../app/deployment', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'deployment route'));
jest.mock('../app/admin-reports', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'reports route'));
jest.mock('../app/admin-fleet', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'fleet route'));
jest.mock('../app/(tabs)/index', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'home tab'));
jest.mock('../app/(tabs)/orders', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'orders tab'));
jest.mock('../app/(tabs)/profile', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'profile tab'));
jest.mock('../app/book/index', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'book route'));
jest.mock('../app/book/items', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'items route'));
jest.mock('../app/book/review', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'review route'));
jest.mock('../app/order/[id]', () => () => jest.requireActual('react').createElement(jest.requireActual('react-native').Text, null, 'order route'));

beforeEach(() => {
  mockAuthState = {user: null, loading: false};
  (isAdminLoginEntry as jest.Mock).mockReturnValue(false);
});

test('App displays loading, guest, onboarding, and admin-account route gates', () => {
  mockAuthState = {user: null, loading: true};
  let view = render(<App />);
  expect(view.getByTestId('app-loading')).toBeTruthy();
  view.unmount();

  mockAuthState = {user: null, loading: false};
  view = render(<App />);
  expect(view.getByText('login route')).toBeTruthy();
  view.unmount();

  mockAuthState = {user: {user_id: 'u1', role: null}, loading: false};
  view = render(<App />);
  expect(view.getByText('onboarding route')).toBeTruthy();
  view.unmount();

  (isAdminLoginEntry as jest.Mock).mockReturnValue(true);
  mockAuthState = {user: {user_id: 'u2', role: 'customer'}, loading: false};
  view = render(<App />);
  expect(view.getByText('admin barrier')).toBeTruthy();
});

test('App registers customer, partner and administrator screens for their session states', () => {
  mockAuthState = {user: {user_id: 'partner', role: 'partner', partner_status: 'incomplete'}, loading: false};
  let view = render(<App />);
  expect(view.getByText('partner form')).toBeTruthy();
  view.unmount();

  (isAdminLoginEntry as jest.Mock).mockReturnValue(false);
  mockAuthState = {user: {user_id: 'admin', role: 'admin'}, loading: false};
  view = render(<App />);
  expect(view.getByText('home tab')).toBeTruthy();
  expect(view.getByText('reports route')).toBeTruthy();
  expect(view.getByText('fleet route')).toBeTruthy();
  expect(view.getByText('order route')).toBeTruthy();
  view.unmount();

  mockAuthState = {user: {user_id: 'customer', role: 'customer'}, loading: false};
  view = render(<App />);
  expect(view.getByText('book route')).toBeTruthy();
  expect(view.getByText('items route')).toBeTruthy();
  expect(view.getByText('review route')).toBeTruthy();
  expect(view.getByText('profile tab')).toBeTruthy();
});
