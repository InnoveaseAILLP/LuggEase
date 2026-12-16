import React from 'react';
import {fireEvent, render} from '@testing-library/react-native';
import {PermissionsAndroid, Platform, Text} from 'react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import * as Keychain from 'react-native-keychain';
import Geolocation from '@react-native-community/geolocation';
import {Storage} from '../src/utils/storage/index';
import {Storage as WebStorage} from '../src/utils/storage/index.web';
import {fileNameFor, uploadForm} from '../src/utils/upload';
import {watchShipmentLocation} from '../src/location';
import {saveReportCSV as saveNativeReport} from '../src/report-download';
import {saveReportCSV as saveWebReport} from '../src/report-download.web';
import {identity} from '../src/firebase';
import {currentEnv, ENVIRONMENTS, loadEnv, setEnv, baseUrl} from '../src/env';
import {appMetadata} from '../src/config';
import {isAdminLoginEntry as isWebAdminEntry} from '../src/login-entry.web';
import {useLocalSearchParams, useRouter} from '../src/router';
import {queryClient} from '../src/query-client';
import {LOGIN, LOGOUT, REGISTER} from '../constants/testIds';
import {toPayload} from '../src/booking';

const mockAuth = {currentUser: {uid: 'u1'}};
const mockDispatch = jest.fn();
const mockNavigation = {dispatch: mockDispatch, canGoBack: jest.fn(() => true), goBack: jest.fn()};
jest.mock('@react-native-community/geolocation', () => ({
  __esModule: true,
  default: {
    setRNConfiguration: jest.fn(), watchPosition: jest.fn(), clearWatch: jest.fn(),
    getCurrentPosition: jest.fn(),
  },
}));
jest.mock('@react-native-firebase/app', () => ({getApp: jest.fn(() => ({}))}));
jest.mock('@react-native-firebase/auth', () => ({
  getAuth: jest.fn(() => mockAuth), onAuthStateChanged: jest.fn(),
  signInWithEmailAndPassword: jest.fn(), createUserWithEmailAndPassword: jest.fn(),
  updateProfile: jest.fn(), sendEmailVerification: jest.fn(), sendPasswordResetEmail: jest.fn(),
  signOut: jest.fn(), reload: jest.fn(), getIdToken: jest.fn(),
  GoogleAuthProvider: {credential: jest.fn((token) => ({token}))}, signInWithCredential: jest.fn(),
}));
jest.mock('@react-native-google-signin/google-signin', () => ({
  GoogleSignin: {configure: jest.fn(), hasPlayServices: jest.fn(), signIn: jest.fn()},
}));
jest.mock('react-native-blob-util', () => ({
  fs: {dirs: {CacheDir: '/cache'}, writeFile: jest.fn(), unlink: jest.fn(), ls: jest.fn()},
  media: {copyToMediaStore: jest.fn()}, open: {optionsMenu: jest.fn()},
}));
jest.mock('@react-navigation/native', () => ({
  useNavigation: jest.fn(() => mockNavigation),
  useRoute: jest.fn(() => ({params: {id: 'O-1'}})),
  StackActions: {push: jest.fn((...args) => ['push', ...args]), replace: jest.fn((...args) => ['replace', ...args]), popToTop: jest.fn(() => ['pop'])},
}));
jest.mock('react-native-safe-area-context', () => ({useSafeAreaInsets: () => ({top: 0, bottom: 0})}));

const originalOS = Platform.OS;
const originalFetch = global.fetch;
const originalFormData = global.FormData;
const originalDocument = global.document;
const originalURL = global.URL;
beforeEach(() => jest.clearAllMocks());
afterEach(() => {
  Object.defineProperty(Platform, 'OS', {configurable: true, value: originalOS});
  global.fetch = originalFetch;
  global.FormData = originalFormData;
  if (originalDocument) global.document = originalDocument;
  else Reflect.deleteProperty(global, 'document');
  global.URL = originalURL;
  jest.restoreAllMocks();
});

test('native storage round-trips normal and secure values and reports persistence failures', async () => {
  jest.spyOn(console, 'warn').mockImplementation(() => undefined);
  const store = new Storage();
  (AsyncStorage.getItem as jest.Mock).mockResolvedValueOnce('42').mockResolvedValueOnce(null).mockRejectedValueOnce(new Error('offline'));
  expect(await store.getItem('answer', 0)).toBe(42);
  expect(await store.getItem('missing', 4)).toBe(4);
  expect(await store.getItem('fail', 4)).toBe(4);
  (AsyncStorage.setItem as jest.Mock).mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('offline'));
  expect(await store.setItem('ok', true)).toBe(true);
  expect(await store.setItem('fail', true)).toBe(false);
  (AsyncStorage.removeItem as jest.Mock).mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('offline'));
  expect(await store.removeItem('ok')).toBe(true);
  expect(await store.removeItem('fail')).toBe(false);
  (Keychain.getGenericPassword as jest.Mock).mockResolvedValueOnce({password: '"secret"'}).mockResolvedValueOnce(false).mockRejectedValueOnce(new Error('locked'));
  expect(await store.secureGet('token', '')).toBe('secret');
  expect(await store.secureGet('missing', 'fallback')).toBe('fallback');
  expect(await store.secureGet('locked', 'fallback')).toBe('fallback');
  (Keychain.setGenericPassword as jest.Mock).mockResolvedValueOnce(true).mockRejectedValueOnce(new Error('locked'));
  expect(await store.secureSet('token', 'secret')).toBe(true);
  expect(await store.secureSet('locked', 'secret')).toBe(false);
  (Keychain.resetGenericPassword as jest.Mock).mockResolvedValueOnce(true).mockRejectedValueOnce(new Error('locked'));
  expect(await store.secureRemove('token')).toBe(true);
  expect(await store.secureRemove('locked')).toBe(false);
});

test('web storage uses the shared JSON/fallback rules for ordinary and secure operations', async () => {
  const warning = jest.spyOn(console, 'warn').mockImplementation(() => undefined);
  const webStore = new WebStorage();
  (AsyncStorage.getItem as jest.Mock).mockResolvedValueOnce('"web"').mockResolvedValueOnce('broken');
  expect(await webStore.getItem('value', '')).toBe('web');
  expect(await webStore.getItem('invalid', 'safe')).toBe('safe');
  (AsyncStorage.setItem as jest.Mock).mockResolvedValue(undefined);
  expect(await webStore.secureSet('key', 9)).toBe(true);
  expect(AsyncStorage.setItem).toHaveBeenCalledWith('key', '9');
  (AsyncStorage.getItem as jest.Mock).mockResolvedValueOnce('"secure-web"');
  expect(await webStore.secureGet('key', 0)).toBe('secure-web');
  (AsyncStorage.getItem as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  expect(await webStore.getItem('offline', 'safe')).toBe('safe');
  (AsyncStorage.setItem as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  expect(await webStore.setItem('offline', 9)).toBe(false);
  (AsyncStorage.removeItem as jest.Mock).mockRejectedValueOnce(new Error('offline'));
  expect(await webStore.removeItem('offline')).toBe(false);
  (AsyncStorage.removeItem as jest.Mock).mockResolvedValue(undefined);
  expect(await webStore.secureRemove('key')).toBe(true);
  expect(warning).toHaveBeenCalledWith(expect.stringContaining('parse error'), expect.any(SyntaxError));
});

test('booking payload trims addresses, omits empty optional values and ignores zero-quantity items', () => {
  const payload = toPayload({
    pickup_address: '  Pickup  ', drop_address: ' Drop ', pickup_city: ' ', drop_city: ' Chennai ',
    pickup_state: 'Tamil Nadu', drop_state: 'Tamil Nadu', distance_km: 'not-a-distance',
    items: {sofa: 2, chair: 0}, service_type: 'shift_only', service_category: 'home_shifting',
    vehicle_key: null, helpers: null, extra_stops: ['  ', ' Stop 1 '], coupon_code: ' ',
    tip: 0, time_slot: '', hours: null, pickup_floor: 0, drop_floor: 1, lift_available: true,
    move_date: '', customer_gstin: ' ',
  });
  expect(payload).toEqual(expect.objectContaining({
    pickup_address: 'Pickup', drop_address: 'Drop', pickup_city: null, drop_city: 'Chennai',
    distance_km: 0, items: [{key: 'sofa', qty: 2}], extra_stops: ['Stop 1'],
    coupon_code: null, time_slot: null, move_date: null, customer_gstin: null,
  }));
});

test('native location sharing checks precise permissions and maps location readings', async () => {
  Object.defineProperty(Platform, 'OS', {configurable: true, value: 'ios'});
  const send = jest.fn();
  (Geolocation.watchPosition as jest.Mock).mockImplementation((success) => {
    success({coords: {latitude: 1, longitude: 2, accuracy: 3}, timestamp: 1000, mocked: true});
    return 17;
  });
  const stop = await watchShipmentLocation(send, jest.fn());
  expect(Geolocation.setRNConfiguration).toHaveBeenCalledWith(expect.objectContaining({authorizationLevel: 'whenInUse'}));
  expect(send).toHaveBeenCalledWith({latitude: 1, longitude: 2, accuracy: 3, captured_at: new Date(1000).toISOString(), mocked: true});
  stop();
  expect(Geolocation.clearWatch).toHaveBeenCalledWith(17);

  Object.defineProperty(Platform, 'OS', {configurable: true, value: 'android'});
  PermissionsAndroid.requestMultiple = jest.fn().mockResolvedValue({
    [PermissionsAndroid.PERMISSIONS.ACCESS_FINE_LOCATION]: PermissionsAndroid.RESULTS.GRANTED,
  });
  const androidStop = await watchShipmentLocation(jest.fn(), jest.fn());
  androidStop();
  expect(PermissionsAndroid.requestMultiple).toHaveBeenCalled();
});

test('upload builds multipart data for native and web, preserving headers and file names', async () => {
  expect(fileNameFor({uri: 'file:///cache/item.jpg?token=secret'})).toBe('item.jpg');
  expect(fileNameFor({uri: 'file:///cache/item.jpg', name: 'chosen.jpg'})).toBe('chosen.jpg');
  const appended: unknown[][] = [];
  class Multipart {
    append(...args: unknown[]) { appended.push(args); }
  }
  global.FormData = Multipart as unknown as typeof FormData;
  global.fetch = jest.fn().mockResolvedValue({ok: true}) as typeof fetch;
  Object.defineProperty(Platform, 'OS', {configurable: true, value: 'ios'});
  await uploadForm('/upload', {fields: {note: 'sample'}, files: {photo: {uri: 'file:///photo.jpg'}}, headers: {'Content-Type': 'ignored', Authorization: 'Bearer test'}});
  expect(appended).toEqual([['note', 'sample'], ['photo', {uri: 'file:///photo.jpg', name: 'photo.jpg', type: 'application/octet-stream'}]]);
  expect(global.fetch).toHaveBeenCalledWith('/upload', expect.objectContaining({method: 'POST', headers: {Authorization: 'Bearer test'}}));
  appended.length = 0;
  Object.defineProperty(Platform, 'OS', {configurable: true, value: 'web'});
  const blob = new Blob(['image']);
  global.fetch = jest.fn().mockResolvedValueOnce({blob: async () => blob}).mockResolvedValueOnce({ok: true}) as typeof fetch;
  await uploadForm('/upload', {method: 'PUT', files: {photo: {uri: 'blob:photo', name: 'image.png', mimeType: 'image/png'}}});
  expect(appended[0][0]).toBe('photo');
  expect(appended[0][2]).toBe('image.png');
  expect((appended[0][1] as Blob).type).toBe('image/png');
});

test('native and browser report exports select their appropriate save mechanism', async () => {
  const blobUtil = jest.requireMock('react-native-blob-util');
  Object.defineProperty(Platform, 'OS', {configurable: true, value: 'android'});
  Object.defineProperty(Platform, 'Version', {configurable: true, value: 35});
  blobUtil.fs.writeFile.mockResolvedValue(undefined);
  blobUtil.fs.unlink.mockResolvedValue(undefined);
  blobUtil.media.copyToMediaStore.mockResolvedValue('download');
  expect(await saveNativeReport('csv', 'LuggEase-Report-orders')).toContain('Downloads');
  expect(blobUtil.media.copyToMediaStore).toHaveBeenCalled();
  blobUtil.fs.unlink.mockRejectedValueOnce(new Error('already removed'));
  blobUtil.fs.ls.mockResolvedValue(['LuggEase-Report-old.csv', 'other.txt']);
  blobUtil.open.optionsMenu.mockResolvedValue(undefined);
  Object.defineProperty(Platform, 'OS', {configurable: true, value: 'ios'});
  expect(await saveNativeReport('csv', 'LuggEase-Report-new')).toContain('Save to Files');
  expect(blobUtil.fs.unlink).toHaveBeenCalledWith('/cache/LuggEase-Report-old.csv');
  blobUtil.open.optionsMenu.mockRejectedValueOnce(new Error('no handler'));
  await expect(saveNativeReport('csv', 'report')).rejects.toThrow('Unable to open the report');

  const click = jest.fn();
  const remove = jest.fn();
  global.document = {createElement: () => ({click, remove}), body: {appendChild: jest.fn()}} as unknown as Document;
  global.URL = {createObjectURL: jest.fn(() => 'blob:csv'), revokeObjectURL: jest.fn()} as unknown as typeof URL;
  jest.useFakeTimers();
  expect(await saveWebReport('a,b', 'report')).toBe('Report CSV downloaded.');
  expect(click).toHaveBeenCalled();
  expect(remove).toHaveBeenCalled();
  jest.advanceTimersByTime(1000);
  expect(global.URL.revokeObjectURL).toHaveBeenCalledWith('blob:csv');
  jest.useRealTimers();
});

test('native identity exposes authentication operations and handles Google sign-in cancellation', async () => {
  const nativeAuth = jest.requireMock('@react-native-firebase/auth');
  const google = jest.requireMock('@react-native-google-signin/google-signin').GoogleSignin;
  const nativeIdentity = identity;
  nativeAuth.onAuthStateChanged.mockReturnValue(jest.fn());
  nativeAuth.createUserWithEmailAndPassword.mockResolvedValue({user: {uid: 'u1'}});
  nativeAuth.getIdToken.mockResolvedValue('jwt');
  nativeAuth.signInWithEmailAndPassword.mockResolvedValue(undefined);
  nativeAuth.updateProfile.mockResolvedValue(undefined);
  nativeAuth.sendEmailVerification.mockResolvedValue(undefined);
  nativeAuth.sendPasswordResetEmail.mockResolvedValue(undefined);
  nativeAuth.signOut.mockResolvedValue(undefined);
  nativeAuth.reload.mockResolvedValue(undefined);
  expect(nativeIdentity.current()).toEqual(mockAuth.currentUser);
  nativeIdentity.subscribe(jest.fn());
  await nativeIdentity.login('a@example.test', 'secret');
  await nativeIdentity.register('Name', 'a@example.test', 'secret');
  await nativeIdentity.verify();
  await nativeIdentity.refresh();
  await nativeIdentity.reset('a@example.test');
  await nativeIdentity.logout();
  expect(await nativeIdentity.token(true)).toBe('jwt');
  await expect(nativeIdentity.google()).rejects.toThrow('temporarily unavailable');
  expect(google.signIn).not.toHaveBeenCalled();
  const Config = jest.requireMock('react-native-config');
  Config.GOOGLE_WEB_CLIENT_ID = 'web-client';
  google.hasPlayServices.mockResolvedValue(true);
  google.signIn.mockResolvedValue({type: 'success', data: {idToken: 'google-token'}});
  await nativeIdentity.google();
  expect(google.configure).toHaveBeenCalledWith({webClientId: 'web-client'});
  google.signIn.mockResolvedValueOnce({type: 'cancel'});
  await expect(nativeIdentity.google()).rejects.toThrow('cancelled');
  google.signIn.mockResolvedValueOnce({type: 'success', data: {idToken: null}});
  await expect(nativeIdentity.google()).rejects.toThrow('could not be completed');
});

test('environment selection, route helpers, browser admin path, and app metadata stay defined', async () => {
  expect(appMetadata.applicationId).toBe('in.innovease.luggease');
  expect(ENVIRONMENTS).toHaveLength(3);
  expect(baseUrl()).toBe('https://test.example');
  await setEnv('qa');
  expect(currentEnv()).toBe('qa');
  await loadEnv();
  expect(baseUrl).toThrow('not available yet');
  await setEnv('development');
  Object.defineProperty(global, 'window', {configurable: true, value: {location: {pathname: '/admin'}}});
  expect(isWebAdminEntry()).toBe(false);
  expect(LOGIN.submitButton).toBe('login-submit-button');
  expect(REGISTER.emailInput).toBe('register-email-input');
  expect(LOGOUT.button).toBe('logout-button');
  expect(queryClient).toBeDefined();
  expect(queryClient.getDefaultOptions()).toEqual({});

  const router = useRouter;
  function Routes() {
    const nav = router();
    const params = useLocalSearchParams<{id: string}>();
    return <>{['/(tabs)', '/login', '/onboarding', '/partner-register', '/deployment', '/admin-reports', '/admin-fleet', '/book', '/book/items', '/book/review', '/order/O-1'].map((path) => <Text key={path} onPress={() => nav.push(path)}>{path}</Text>)}<Text onPress={() => nav.replace('/login')}>replace</Text><Text onPress={() => nav.back()}>back</Text><Text onPress={() => nav.canGoBack()}>can-back</Text><Text onPress={() => nav.dismissAll()}>dismiss</Text><Text>{params.id}</Text><Text onPress={() => nav.push('/unknown')}>unknown</Text></>;
  }
  const view = render(<Routes />);
  fireEvent.press(view.getByText('/order/O-1'));
  for (const path of ['/(tabs)', '/login', '/onboarding', '/partner-register', '/deployment', '/admin-reports', '/admin-fleet', '/book', '/book/items', '/book/review']) fireEvent.press(view.getByText(path));
  fireEvent.press(view.getByText('replace'));
  fireEvent.press(view.getByText('back'));
  fireEvent.press(view.getByText('can-back'));
  fireEvent.press(view.getByText('dismiss'));
  expect(mockDispatch).toHaveBeenCalledWith(expect.arrayContaining(['push', 'Order', {id: 'O-1'}]));
  expect(view.getByText('O-1')).toBeTruthy();
  expect(() => fireEvent.press(view.getByText('unknown'))).toThrow('Unknown route');

  ENVIRONMENTS[2].url = 'http://insecure.example';
  await setEnv('production');
  expect(baseUrl).toThrow('secure booking service');
  ENVIRONMENTS[2].url = '';
  await setEnv('development');
});
