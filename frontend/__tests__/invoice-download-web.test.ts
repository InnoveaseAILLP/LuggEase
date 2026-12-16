import {apiPdf} from '../src/api';
import {downloadInvoice} from '../src/invoice-download.web';

jest.mock('../src/api',()=>({apiPdf:jest.fn()}));

const originalDocument=global.document;
const originalURL=global.URL;
afterEach(()=>{
  jest.useRealTimers();
  global.URL=originalURL;
  if(originalDocument)global.document=originalDocument;
  else Reflect.deleteProperty(global,'document');
});

test('browser invoice download encodes the order route and sanitizes its filename',async()=>{
  const click=jest.fn(),remove=jest.fn(),appendChild=jest.fn();
  const link={href:'',download:'',click,remove};
  const createObjectURL=jest.fn(()=> 'blob:invoice');
  const revokeObjectURL=jest.fn();
  global.document={createElement:()=>link,body:{appendChild}} as unknown as Document;
  global.URL={createObjectURL,revokeObjectURL} as unknown as typeof URL;
  (apiPdf as jest.Mock).mockResolvedValue(new Blob(['invoice']));
  jest.useFakeTimers();

  await expect(downloadInvoice('ORDER/1','INV/001')).resolves.toBe('PDF downloaded.');
  expect(apiPdf).toHaveBeenCalledWith('/orders/ORDER%2F1/invoice.pdf');
  expect(link.download).toMatch(/^LuggEase-Sales-Invoice-INV-001\.pdf$/);
  expect(appendChild).toHaveBeenCalledWith(link);
  expect(click).toHaveBeenCalled();
  expect(remove).toHaveBeenCalled();
  jest.advanceTimersByTime(1000);
  expect(revokeObjectURL).toHaveBeenCalledWith('blob:invoice');
});
