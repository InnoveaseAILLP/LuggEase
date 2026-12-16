import React from 'react';
import {act,fireEvent,render,waitFor} from '@testing-library/react-native';
import {ActivityIndicator, Modal, RefreshControl} from 'react-native';
import OrderDetail from '../app/order/[id]';
import {api} from '../src/api';
jest.mock('../src/api',()=>({api:jest.fn()}));
jest.mock('../src/router',()=>({useLocalSearchParams:()=>({id:'QA-ORDER'}),useRouter:()=>({back:jest.fn(),canGoBack:()=>true})}));
jest.mock('react-native-safe-area-context',()=>({useSafeAreaInsets:()=>({bottom:0})}));
jest.mock('react-native-keyboard-controller',()=>{
 // eslint-disable-next-line @typescript-eslint/no-require-imports
 const N=require('react-native');return {KeyboardAwareScrollView:N.ScrollView,KeyboardStickyView:N.View};
});
jest.mock('../src/theme',()=>({useTheme:()=>({colors:{}}),makeStyles:()=>()=>({})}));
let mockRole='partner';
jest.mock('../src/auth',()=>({useAuth:()=>({user:{user_id:mockRole==='partner'?'driver':'customer',role:mockRole}})}));
let mockOrder:any;
let mockOrderLoading=false;
let mockPartners:any[]=[];
const mockRefresh=jest.fn();
const mockOrderToast=jest.fn();
jest.mock('@tanstack/react-query',()=>({useQuery:(options:any)=>options.queryKey[0]==='order'?{data:mockOrder,isLoading:mockOrderLoading,isRefetching:false,refetch:mockRefresh}:{data:mockPartners,isLoading:false},useQueryClient:()=>({invalidateQueries:jest.fn()})}));
jest.mock('../src/components/shipment-workflow',()=>({ShipmentWorkflow:(p:any)=>jest.requireActual('react').createElement(jest.requireActual('react-native').Pressable,{testID:'shipment-workflow-change',onPress:p.onChanged})}));
jest.mock('../src/components/invoice-card',()=>({InvoiceCard:()=>null,useCatalog:()=>({data:{payment_configuration:{enabled:false},vehicles:[{key:'mini_truck',name:'Mini truck',icon:'truck'}]}})}));
jest.mock('../src/components/pay-button',()=>({PayButton:()=>null}));
jest.mock('../src/components/ui',()=>{
 // eslint-disable-next-line @typescript-eslint/no-require-imports
 const R=require('react'),N=require('react-native');
 return {Card:N.View,SectionTitle:N.Text,ScreenHeader:(p:any)=>R.createElement(N.Pressable,{testID:p.testID,onPress:p.onBack},R.createElement(N.Text,null,p.title)),Icon:()=>null,StatusBadge:()=>null,Row:()=>null,inr:String,useToast:()=>mockOrderToast,space:{sm:8,md:16,lg:24,xl:32},radius:{pill:100},STATUS_LABEL:{},Input:(p:any)=>R.createElement(N.TextInput,p),Button:(p:any)=>R.createElement(N.Pressable,{testID:p.testID,onPress:p.onPress,disabled:p.disabled||p.loading,accessibilityState:{disabled:!!(p.disabled||p.loading)}},R.createElement(N.Text,null,p.title))};
});
beforeEach(()=>{jest.clearAllMocks();(api as jest.Mock).mockResolvedValue({});mockRole='partner';mockOrderLoading=false;mockPartners=[];mockOrder={order_id:'QA-ORDER',customer_id:'customer',partner_id:'driver',status:'in_transit',requires_delivery_signature:true,created_at:'2026-11-16',pickup_address:'Public Pickup',drop_address:'Public Drop',pickup_state:'Tamil Nadu',drop_state:'Tamil Nadu',timeline:[],quote:{items:[{key:'sofa',name:'Sofa',qty:1,total_kg:40}],service_type:'shift_only',vehicle:{name:'Mini Truck'},distance_km:10,total_weight_kg:70,hours:1}};});
test('partner cannot mark Delivered before the final customer signature',async()=>{
 const view=render(<OrderDetail/>);fireEvent.press(view.getByTestId('order-next-status-button'));expect(api).not.toHaveBeenCalled();
 mockOrder={...mockOrder,delivery_signature_completed_at:'2026-11-16T12:00:00Z'};view.rerender(<OrderDetail/>);
 fireEvent.press(view.getByTestId('order-next-status-button'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-ORDER/status',{method:'POST',body:{status:'delivered',otp:undefined}}));
});
test('partner pickup requires the customer OTP and then starts the trip',async()=>{
 mockOrder={...mockOrder,status:'assigned'};const view=render(<OrderDetail/>);
 fireEvent.changeText(view.getByTestId('pickup-otp-input'),'1234');fireEvent.press(view.getByTestId('order-next-status-button'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-ORDER/status',{method:'POST',body:{status:'picked_up',otp:'1234'}}));
 mockOrder={...mockOrder,status:'picked_up'};view.rerender(<OrderDetail/>);
 fireEvent.press(view.getByTestId('order-next-status-button'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-ORDER/status',{method:'POST',body:{status:'in_transit',otp:undefined}}));
});
test('delivered customer can submit five stars with overall delivery comments',async()=>{
 mockRole='customer';mockOrder={...mockOrder,status:'delivered'};const view=render(<OrderDetail/>);
 expect(view.getByText('Rate your delivery experience')).toBeTruthy();fireEvent.press(view.getByTestId('rating-star-5'));
 fireEvent.changeText(view.getByTestId('rating-comment-input'),'TEST - careful handling, useful tracking and timely delivery.');
 fireEvent.press(view.getByTestId('rating-submit-button'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-ORDER/rate',{method:'POST',body:{stars:5,comment:'TEST - careful handling, useful tracking and timely delivery.'}}));
});
test('assigned partner must capture signatures before pickup and collect balance before transit',async()=>{
 mockOrder={...mockOrder,status:'assigned',requires_pickup_signatures:true,payment_plan:{total_paise:191600,advance_paise:95800,balance_paise:95800,paid_paise:95800,balance_paid_paise:0}};
 const v=render(<OrderDetail/>);
 fireEvent.changeText(v.getByTestId('pickup-otp-input'),'1234');
 fireEvent.press(v.getByTestId('order-next-status-button'));expect(api).not.toHaveBeenCalled();
 mockOrder={...mockOrder,pickup_signatures_completed_at:'2026-11-17T10:00:00Z'};v.rerender(<OrderDetail/>);
 fireEvent.press(v.getByTestId('order-next-status-button'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-ORDER/status',expect.objectContaining({body:{status:'picked_up',otp:'1234'}})));
 (api as jest.Mock).mockClear();mockOrder={...mockOrder,status:'picked_up'};v.rerender(<OrderDetail/>);
 fireEvent.press(v.getByTestId('order-next-status-button'));expect(api).not.toHaveBeenCalled();
 mockOrder={...mockOrder,payment_plan:{...mockOrder.payment_plan,paid_paise:191600,balance_paid_paise:95800}};v.rerender(<OrderDetail/>);
 fireEvent.press(v.getByTestId('order-next-status-button'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-ORDER/status',expect.objectContaining({body:{status:'in_transit',otp:undefined}})));
});
test.each(['customer','admin'])('%s cannot advance assigned delivery statuses',role=>{
 mockRole=role;mockOrder={...mockOrder,status:'assigned'};
 const v=render(<OrderDetail/>);expect(v.queryByTestId('order-next-status-button')).toBeNull();
});

test('test pickup balance is explicit, records no money and unlocks Start trip after refresh',async()=>{
 mockOrder={...mockOrder,is_test:true,status:'picked_up',pickup_signatures_completed_at:'2026-11-17T10:00:00Z',payment_plan:{total_paise:191600,balance_paise:95800,paid_paise:95800}};
 const v=render(<OrderDetail/>);
 expect(v.getByTestId('order-next-status-button').props.accessibilityState.disabled).toBe(true);
 fireEvent.press(v.getByTestId('simulate-pickup-balance-button'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-ORDER/simulate-pickup-balance',{method:'POST',body:{confirm_no_money_received:true}}));
 mockOrder={...mockOrder,payment_plan:{...mockOrder.payment_plan,paid_paise:191600,balance_paid_paise:95800}};v.rerender(<OrderDetail/>);
 expect(v.getByTestId('order-next-status-button').props.accessibilityState.disabled).toBe(false);
});
test('real orders never show a simulated balance action',()=>{
 mockOrder={...mockOrder,status:'picked_up',pickup_signatures_completed_at:'2026-11-17T10:00:00Z',payment_plan:{total_paise:191600,balance_paise:95800,paid_paise:95800}};
 const v=render(<OrderDetail/>);expect(v.queryByTestId('simulate-pickup-balance-button')).toBeNull();
});

test('order view handles loading, partner job acceptance, cancellation and administrator assignment',async()=>{
 mockOrderLoading=true;
 const loading=render(<OrderDetail/>);
 expect(loading.UNSAFE_getByType(ActivityIndicator)).toBeTruthy();
 fireEvent.press(loading.getByTestId('order-detail'));
 loading.unmount();
 mockOrderLoading=false;

 mockOrder={...mockOrder,status:'paid',partner_id:undefined};
 mockRole='partner';
 const accept=render(<OrderDetail/>);
 fireEvent.press(accept.getByTestId('order-accept-button'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-ORDER/accept',{method:'POST',body:undefined}));
 accept.unmount();

 mockOrder={...mockOrder,status:'assigned',partner_id:'driver'};
 mockRole='customer';
 const cancel=render(<OrderDetail/>);
 fireEvent.press(cancel.getByTestId('cancel-order-button'));
 expect(cancel.getByTestId('cancel-confirm-dialog')).toBeTruthy();
 fireEvent.press(cancel.getByTestId('cancel-dismiss-button'));
 fireEvent.press(cancel.getByTestId('cancel-order-button'));
 fireEvent.press(cancel.getByTestId('cancel-confirm-button'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-ORDER/cancel',{method:'POST',body:undefined}));
 cancel.unmount();

 mockOrder={...mockOrder,status:'paid'};
 mockRole='admin';
 mockPartners=[{user_id:'partner-2',partner_profile:{full_name:'Pat',vehicle_type:'mini_truck',vehicle_number:'TN1',city:'Town'}}];
 const assign=render(<OrderDetail/>);
 fireEvent.press(assign.getByTestId('admin-assign-button'));
 fireEvent.press(assign.getByTestId('assign-modal-backdrop'));
 fireEvent.press(assign.getByTestId('admin-assign-button'));
 fireEvent.press(assign.getByTestId('assign-partner-partner-2'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/admin/orders/QA-ORDER/assign',{method:'POST',body:{partner_id:'partner-2'}}));
});

test('administrator records completed settlement details for delivered orders',async()=>{
 mockRole='admin';
 mockOrder={...mockOrder,status:'delivered',is_test:false,settlement:{status:'pending',account_holder:'Pat',bank_name:'Bank',account_number_masked:'XXXX1234',ifsc:'SBIN0001234',upi_id:'pat@upi'},quote:{...mockOrder.quote,taxable_value:1000,commission_rate:5,platform_commission:50,partner_payout:950,tip:25}};
 const view=render(<OrderDetail/>);
 expect(view.getByTestId('settlement-card')).toBeTruthy();
 fireEvent.changeText(view.getByTestId('settle-utr-input'),'ABCD1234');
 fireEvent.press(view.getByTestId('settle-order-button'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/admin/orders/QA-ORDER/settle',{method:'POST',body:{utr:'ABCD1234'}}));
});

test('missing and cancelled orders show safe fallbacks and assignment availability',()=>{
 const original=mockOrder;
 mockOrder=null;
 const missing=render(<OrderDetail/>);
 expect(missing.UNSAFE_getByType(ActivityIndicator)).toBeTruthy();
 missing.unmount();
 mockOrder={...original,status:'cancelled',refund_note:'Refund review pending',extra_stops:['Second stop']};
 const cancelled=render(<OrderDetail/>);
 expect(cancelled.getByText('Refund review pending')).toBeTruthy();
 expect(cancelled.getByText('Stop 1: Second stop')).toBeTruthy();
 cancelled.unmount();
 mockRole='admin';mockOrder={...original,status:'paid'};mockPartners=[];
 const assignment=render(<OrderDetail/>);
 fireEvent.press(assignment.getByTestId('admin-assign-button'));
 expect(assignment.getByText('No approved partners yet.')).toBeTruthy();
});

test('order header, refresh, confirmation callbacks and action errors are handled',async()=>{
 mockOrder={...mockOrder,requires_delivery_signature:false};
 const view=render(<OrderDetail/>);
 fireEvent.press(view.getByTestId('order-detail'));
 fireEvent.press(view.getByTestId('shipment-workflow-change'));
 await act(async()=>{view.UNSAFE_getByType(RefreshControl).props.onRefresh();});
 const modals=view.UNSAFE_getAllByType(Modal);
 modals.forEach(modal=>modal.props.onRequestClose?.());
 (api as jest.Mock).mockRejectedValueOnce(new Error('offline'));
 fireEvent.press(view.getByTestId('order-next-status-button'));
 await waitFor(()=>expect(mockOrderToast).toHaveBeenCalledWith('Unable to connect. Check your internet connection and try again.','error'));
});
