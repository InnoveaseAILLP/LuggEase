const mockRegister = jest.fn();
const mockRun = jest.fn();
jest.mock('../App', () => () => null);
jest.mock('../web.css', () => ({}));

import {AppRegistry} from 'react-native';
jest.spyOn(AppRegistry, 'registerComponent').mockImplementation((...args: any[]) => mockRegister(...args));
jest.spyOn(AppRegistry, 'runApplication').mockImplementation((...args: any[]) => mockRun(...args));

beforeEach(() => {
  jest.clearAllMocks();
});

test('native entrypoint registers the root component from app metadata', () => {
  jest.requireActual('../index');
  expect(AppRegistry.registerComponent).toHaveBeenCalledWith('LuggEase', expect.any(Function));
});

test('web entrypoint registers and starts the browser root', () => {
  const root = {id: 'root'};
  global.document = {getElementById: jest.fn(() => root)} as unknown as Document;
  jest.requireActual('../index.web');
  expect(AppRegistry.registerComponent).toHaveBeenCalledWith('LuggEase', expect.any(Function));
  expect(AppRegistry.runApplication).toHaveBeenCalledWith('LuggEase', {initialProps: {}, rootTag: root});
});
