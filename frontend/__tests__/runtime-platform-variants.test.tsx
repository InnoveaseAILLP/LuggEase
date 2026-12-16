import React from 'react';
import {act, fireEvent, render} from '@testing-library/react-native';
import {Platform, Text} from 'react-native';
import {apiPdf} from '../src/api';
import {ErrorBoundary} from '../src/components/error-boundary';
import {DeliveryTimeSelect as WebDeliveryTimeSelect} from '../src/components/delivery-time-select.web';
import {LinearGradient as NativeLinearGradient} from '../src/components/linear-gradient';
import {LinearGradient as WebLinearGradient} from '../src/components/linear-gradient.web';
import {ShipmentMap as NativeShipmentMap} from '../src/components/shipment-map';
import {ShipmentMap as WebShipmentMap} from '../src/components/shipment-map.web';
import {SignaturePad as NativeSignaturePad} from '../src/components/signature-pad';
import {SignaturePad as WebSignaturePad} from '../src/components/signature-pad.web';
import {downloadDocument} from '../src/invoice-download.web';

const mockInject = jest.fn();
const originalOS = Platform.OS;
const originalWindow = global.window;
const originalDocument = global.document;
const originalCreateObjectURL = URL.createObjectURL;
const originalRevokeObjectURL = URL.revokeObjectURL;
jest.mock('../src/api', () => ({apiPdf: jest.fn()}));
jest.mock('react-native-linear-gradient', () => {
  const R = jest.requireActual('react');
  const N = jest.requireActual('react-native');
  return {__esModule: true, default: R.forwardRef((props: any, ref: any) => R.createElement(N.View, {...props, ref}))};
});
jest.mock('react-native-webview', () => {
  const R = jest.requireActual('react');
  const N = jest.requireActual('react-native');
  const WebView = R.forwardRef((props: any, ref: any) => {
    R.useImperativeHandle(ref, () => ({injectJavaScript: mockInject}));
    return R.createElement(N.View, {...props, testID: 'native-webview'});
  });
  return {WebView};
});

afterEach(() => {
  jest.restoreAllMocks();
  jest.useRealTimers();
  Object.defineProperty(Platform, 'OS', {configurable: true, value: originalOS});
  Object.defineProperty(global, 'window', {configurable: true, value: originalWindow});
  Object.defineProperty(global, 'document', {configurable: true, value: originalDocument});
  if (originalCreateObjectURL) Object.defineProperty(URL, 'createObjectURL', {configurable: true, value: originalCreateObjectURL});
  else Reflect.deleteProperty(URL, 'createObjectURL');
  if (originalRevokeObjectURL) Object.defineProperty(URL, 'revokeObjectURL', {configurable: true, value: originalRevokeObjectURL});
  else Reflect.deleteProperty(URL, 'revokeObjectURL');
});

test('error boundary logs crashes, retries on native, and reloads on web', async () => {
  const log = jest.spyOn(console, 'error').mockImplementation(() => undefined);
  let broken = true;
  function FailingChild() {
    if (broken) throw new Error('render failed');
    return <Text>Recovered child</Text>;
  }

  const native = render(<ErrorBoundary><FailingChild /></ErrorBoundary>);
  expect(native.getByTestId('error-fallback')).toBeTruthy();
  expect(log).toHaveBeenCalled();
  broken = false;
  fireEvent.press(native.getByTestId('error-fallback-reload'));
  expect(native.getByText('Recovered child')).toBeTruthy();
  native.unmount();

  Object.defineProperty(Platform, 'OS', {configurable: true, value: 'web'});
  broken = true;
  const reload = jest.fn();
  Object.defineProperty(global, 'window', {configurable: true, value: {location: {reload}}});
  const web = render(<ErrorBoundary><FailingChild /></ErrorBoundary>);
  fireEvent.press(web.getByTestId('error-fallback-reload'));
  expect(reload).toHaveBeenCalled();
  web.unmount();
});

test('web error-boundary retries if browser reload throws', () => {
  Object.defineProperty(Platform, 'OS', {configurable: true, value: 'web'});
  const reload = jest.fn(() => { throw new Error('reload blocked'); });
  Object.defineProperty(global, 'window', {configurable: true, value: {location: {reload}}});
  jest.spyOn(console, 'error').mockImplementation(() => undefined);
  let broken = true;
  function FailingChild() {
    if (broken) throw new Error('render failed');
    return <Text>Recovered after reload failure</Text>;
  }
  const view = render(<ErrorBoundary><FailingChild /></ErrorBoundary>);
  broken = false;
  fireEvent.press(view.getByTestId('error-fallback-reload'));
  expect(reload).toHaveBeenCalled();
  expect(view.getByText('Recovered after reload failure')).toBeTruthy();
});

test('renders native and web gradient and delivery-time controls', () => {
  const onChange = jest.fn();
  const view = render(<>
    <NativeLinearGradient testID="native-gradient" colors={['#111', '#fff']} />
    <WebLinearGradient testID="web-gradient" colors={['#111', '#fff']} />
    <WebDeliveryTimeSelect value="09:30" onChange={onChange} />
  </>);
  expect(view.getByTestId('native-gradient')).toBeTruthy();
  expect(view.getByTestId('web-gradient').props.style[1].backgroundImage).toBe('linear-gradient(#111,#fff)');
  fireEvent(view.getByLabelText('Delivery hour (India time)'), 'change', {target: {value: '10'}});
  fireEvent(view.getByLabelText('Delivery minute (India time)'), 'change', {target: {value: '45'}});
  expect(onChange.mock.calls).toEqual([['10:30'], ['09:45']]);
});

test('native shipment workflow embeds safe webview callbacks and signature parsing', () => {
  const points = [{latitude: 1, longitude: 2}];
  const map = render(<NativeShipmentMap points={points} />);
  expect(mockInject).toHaveBeenCalledWith(expect.stringContaining(JSON.stringify(points)));
  const webview = map.getByTestId('native-webview');
  act(() => webview.props.onLoadEnd());
  expect(webview.props.onShouldStartLoadWithRequest({url: 'https://luggease.innovease-ai.in/tracking-map.html'})).toBe(true);
  expect(webview.props.onShouldStartLoadWithRequest({url: 'https://example.test/'})).toBe(false);
  map.unmount();

  const onChange = jest.fn();
  const signature = render(<NativeSignaturePad onChange={onChange} />);
  const pad = signature.getByTestId('native-webview');
  expect(pad.props.source.html).toContain('Clear signature');
  act(() => pad.props.onMessage({nativeEvent: {data: JSON.stringify({signature: 'data:image/png;base64,abc'})}}));
  act(() => pad.props.onMessage({nativeEvent: {data: 'not-json'}}));
  act(() => pad.props.onMessage({nativeEvent: {data: JSON.stringify({signature: 'x'.repeat(165000)})}}));
  expect(onChange).toHaveBeenCalledTimes(1);
});

test('web shipment map and signature listeners render and clean up', () => {
  const added = jest.fn();
  const removed = jest.fn();
  Object.defineProperty(global, 'window', {
    configurable: true,
    value: {location: {origin: 'https://luggease.innovease-ai.in'}, addEventListener: added, removeEventListener: removed},
  });
  const points = [{latitude: 3, longitude: 4}];
  const map = render(<WebShipmentMap points={points} />);
  const iframe = map.UNSAFE_getByType('iframe' as any);
  act(() => iframe.props.onLoad());
  expect(iframe.props.src).toBe('https://luggease.innovease-ai.in/tracking-map.html');
  map.unmount();

  const onChange = jest.fn();
  const signature = render(<WebSignaturePad onChange={onChange} />);
  const message = added.mock.calls.find(([type]) => type === 'message')?.[1] as EventListener;
  expect(message).toBeDefined();
  const event = (origin: string, signature: string) => {
    const result = new MessageEvent('message', {origin, data: {signature}});
    Object.defineProperty(result, 'source', {value: undefined});
    return result;
  };
  act(() => message(event('', 'data:image/png;base64,abc')));
  act(() => message(event('https://evil.test', 'x')));
  act(() => message(event('', 'x'.repeat(165000))));
  expect(onChange).toHaveBeenCalledTimes(1);
  signature.unmount();
  expect(removed).toHaveBeenCalledWith('message', message);
});

test('browser document downloads sanitize invoice labels and revoke temporary URLs', async () => {
  const link = {href: '', download: '', click: jest.fn(), remove: jest.fn()};
  const appendChild = jest.fn();
  Object.defineProperty(global, 'document', {
    configurable: true,
    value: {createElement: jest.fn(() => link), body: {appendChild}},
  });
  const createObjectURL = jest.fn(() => 'blob:document');
  const revokeObjectURL = jest.fn();
  Object.defineProperty(URL, 'createObjectURL', {configurable: true, value: createObjectURL});
  Object.defineProperty(URL, 'revokeObjectURL', {configurable: true, value: revokeObjectURL});
  (apiPdf as jest.Mock).mockResolvedValue(new Blob(['pdf']));
  jest.useFakeTimers();

  await expect(downloadDocument('/orders/1/invoice.pdf', 'INV/123?')).resolves.toBe('PDF downloaded.');
  expect(link.download).toBe('LuggEase-Sales-Invoice-INV-123-.pdf');
  expect(appendChild).toHaveBeenCalledWith(link);
  expect(link.click).toHaveBeenCalled();
  expect(link.remove).toHaveBeenCalled();
  act(() => jest.advanceTimersByTime(1000));
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:document');

  await downloadDocument('/orders/1/agreement.pdf', 'AGREEMENT-1');
  expect(link.download).toBe('LuggEase-Transfer-Agreement-AGREEMENT-1.pdf');
});
