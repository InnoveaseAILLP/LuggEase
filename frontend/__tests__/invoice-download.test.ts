import {Platform} from 'react-native';
import {fs, media, open} from 'react-native-blob-util';
import {apiPdf} from '../src/api';
import {downloadInvoice,downloadDocument} from '../src/invoice-download';
jest.mock('../src/api', () => ({apiPdf:jest.fn()}));
jest.mock('react-native-blob-util', () => ({
  fs:{dirs:{CacheDir:'/cache'},writeFile:jest.fn().mockResolvedValue(1),unlink:jest.fn().mockResolvedValue(undefined),ls:jest.fn().mockResolvedValue([])},
  media:{copyToMediaStore:jest.fn().mockResolvedValue('content://download/1')},
  open:{optionsMenu:jest.fn().mockResolvedValue(undefined),file:jest.fn().mockResolvedValue(undefined)},
}));
const originalReader=global.FileReader;
const originalOS=Platform.OS, originalVersion=Platform.Version;
beforeEach(() => {
  jest.clearAllMocks();
  global.FileReader=class {
    result='data:application/pdf;base64,JVBERi0='; onload: () => void = () => {};
    readAsDataURL() { this.onload(); }
  } as any;
  (apiPdf as jest.Mock).mockResolvedValue(new Blob(['%PDF-1.7']));
});
afterEach(() => {global.FileReader=originalReader; Object.defineProperty(Platform,'OS',{value:originalOS,configurable:true}); Object.defineProperty(Platform,'Version',{value:originalVersion,configurable:true});});
test('Android 10+ saves a private authenticated PDF to Downloads and cleans temporary file', async () => {
  Object.defineProperty(Platform,'OS',{value:'android',configurable:true});
  Object.defineProperty(Platform,'Version',{value:31,configurable:true});
  await expect(downloadInvoice('order1','LE/001')).resolves.toContain('Downloads');
  expect(apiPdf).toHaveBeenCalledWith('/orders/order1/invoice.pdf');
  expect(media.copyToMediaStore).toHaveBeenCalledWith(expect.objectContaining({mime:'application/pdf',parentFolder:'LuggEase',name:expect.stringMatching(/^LuggEase-Sales-Invoice-LE-001-/)}),'Download',expect.stringContaining('/cache/'));
  expect(fs.unlink).toHaveBeenCalledWith(expect.stringContaining('/cache/'));
});
test('iOS opens the system document menu with Save to Files', async () => {
  Object.defineProperty(Platform,'OS',{value:'ios',configurable:true});
  await expect(downloadInvoice('order1','LE/001')).resolves.toContain('Save to Files');
  expect(open.optionsMenu).toHaveBeenCalledWith(expect.stringContaining('.pdf'));
  expect(media.copyToMediaStore).not.toHaveBeenCalled();
});

test('transfer agreements download with an agreement filename rather than sales invoice', async () => {
  Object.defineProperty(Platform,'OS',{value:'android',configurable:true});
  Object.defineProperty(Platform,'Version',{value:31,configurable:true});
  await downloadDocument('/agreements/LTA-TEST/document.pdf','LTA-TEST');
  expect(apiPdf).toHaveBeenCalledWith('/agreements/LTA-TEST/document.pdf');
  expect(media.copyToMediaStore).toHaveBeenCalledWith(expect.objectContaining({name:expect.stringMatching(/^LuggEase-Transfer-Agreement-LTA-TEST-/)}),'Download',expect.stringContaining('/cache/'));
});

test('unsupported Android viewers return recovery guidance', async () => {
  Object.defineProperty(Platform,'OS',{value:'android',configurable:true});
  Object.defineProperty(Platform,'Version',{value:28,configurable:true});
  (open.file as jest.Mock).mockRejectedValueOnce(new Error('no viewer'));
  await expect(downloadInvoice('order1','LE/001')).rejects.toThrow('No PDF viewer is available');
});

test('old cached invoices are cleaned up best-effort after opening a PDF', async () => {
  Object.defineProperty(Platform,'OS',{value:'ios',configurable:true});
  (fs.ls as jest.Mock).mockResolvedValueOnce(['LuggEase-Sales-Invoice-old.pdf','unrelated.pdf']);
  (fs.unlink as jest.Mock).mockRejectedValueOnce(new Error('file already removed'));
  await expect(downloadInvoice('order1','LE/001')).resolves.toContain('Save to Files');
  expect(fs.unlink).toHaveBeenCalledWith('/cache/LuggEase-Sales-Invoice-old.pdf');
});
