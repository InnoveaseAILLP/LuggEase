import React from 'react';
import {fireEvent,render,waitFor} from '@testing-library/react-native';
import {Linking, Switch} from 'react-native';
import {ShipmentWorkflow} from '../src/components/shipment-workflow';
import {api} from '../src/api';
import {downloadDocument} from '../src/invoice-download';
import type {Order} from '../src/types';
jest.mock('../src/api',()=>({api:jest.fn()}));
jest.mock('../src/invoice-download',()=>({downloadDocument:jest.fn()}));
let mockWorkflowRole='customer';
let mockCatalog:any={payment_configuration:{enabled:false}};
let mockEvidence:any={};
const mockToast=jest.fn();
jest.mock('../src/auth',()=>({useAuth:()=>({user:{user_id:mockWorkflowRole==='partner'?'driver':'customer',role:mockWorkflowRole}})}));
beforeEach(()=>{jest.clearAllMocks();mockWorkflowRole='customer';mockCatalog={payment_configuration:{enabled:false}};mockEvidence={};});
jest.mock('@tanstack/react-query',()=>({useQuery:()=>mockEvidence}));
jest.mock('../src/theme',()=>({useTheme:()=>({colors:{}})}));
jest.mock('../src/components/invoice-card',()=>({useCatalog:()=>({data:mockCatalog})}));
jest.mock('../src/components/shipment-tracking',()=>({ShipmentTracking:()=>null}));
jest.mock('../src/components/shipment-map',()=>({ShipmentMap:()=>null}));
jest.mock('../src/components/signature-pad',()=>({
 SignaturePad:({onChange}:{onChange:(value:string)=>void})=>{
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const R=require('react'),N=require('react-native');
  return R.createElement(N.Pressable,{testID:'workflow-signature',onPress:()=>onChange('data:image/png;base64,signature')});
 },
}));
jest.mock('../src/components/ui',()=>{
 // eslint-disable-next-line @typescript-eslint/no-require-imports
 const R=require('react'),N=require('react-native');
 return {Card:N.View,SectionTitle:N.Text,Input:(p:any)=>R.createElement(N.TextInput,{...p,accessibilityLabel:p.label}),space:{sm:8,md:16},inr:String,useToast:()=>mockToast,Button:(p:any)=>R.createElement(N.Pressable,{onPress:p.onPress,disabled:p.disabled||p.loading,testID:p.testID||p.title,accessibilityState:{disabled:!!(p.disabled||p.loading)}},R.createElement(N.Text,null,p.title))};
});
test('invoice review cannot request an unissued invoice and becomes available after advance',async()=>{
 const order={order_id:'QA-INVOICE',customer_id:'customer',status:'pending_payment',agreement_id:'QA-AGREEMENT',quote:{grand_total:1916},payment_plan:{advance_paise:95800,balance_paise:95800,total_paise:191600,paid_paise:0}} as Order;
 const v=render(<ShipmentWorkflow order={order} onChanged={jest.fn()}/>);
 expect(v.getByTestId('review-pickup-invoice-button').props.accessibilityState.disabled).toBe(true);
 expect(v.getByText('Your sales invoice will be available after the 50% booking advance is confirmed.')).toBeTruthy();
 fireEvent.press(v.getByTestId('review-pickup-invoice-button'));
 expect(downloadDocument).not.toHaveBeenCalled();
 v.rerender(<ShipmentWorkflow order={{...order,status:'paid',invoice_no:'QA-ISSUED'}} onChanged={jest.fn()}/>);
 expect(v.getByTestId('review-pickup-invoice-button').props.accessibilityState.disabled).toBe(false);
 fireEvent.press(v.getByTestId('review-pickup-invoice-button'));
 await waitFor(()=>expect(downloadDocument).toHaveBeenCalledWith('/orders/QA-INVOICE/pickup-invoice.pdf','QA-INVOICE-Pickup-Invoice'));
});
test('simulated orders display no-money-received guidance and cannot reconcile real payments',()=>{
 const o={order_id:'QA-TEST',customer_id:'customer',is_test:true,status:'paid',invoice_no:'TEST-QA',quote:{grand_total:1916},payment_plan:{advance_paise:95800,balance_paise:95800,total_paise:191600,advance_paid_paise:95800,paid_paise:95800}} as Order;
 const v=render(<ShipmentWorkflow order={o} onChanged={jest.fn()}/>);
 expect(v.getByText(/TEST ORDER — booking advance simulated/)).toBeTruthy();
 expect(v.getByText(/Simulated for testing/)).toBeTruthy();
 expect(v.queryByText('Refresh payment status')).toBeNull();
});

test('revision gives inline reason guidance and submits a valid test time',async()=>{
 const clock=jest.spyOn(Date,'now').mockReturnValue(Date.parse('2026-11-17T10:00:00Z'));
 try{
  mockWorkflowRole='partner';(api as jest.Mock).mockResolvedValue({});
  const o={order_id:'QA-ETA',customer_id:'customer',partner_id:'driver',is_test:true,status:'picked_up',quote:{grand_total:1916}} as Order;
  const v=render(<ShipmentWorkflow order={o} onChanged={jest.fn()}/>);
  fireEvent.changeText(v.getByTestId('delivery-revision-date'),'17-11-2026');fireEvent.press(v.getByTestId('delivery-revision-hour'));fireEvent.press(v.getByTestId('delivery-hour-option-17'));fireEvent.press(v.getByTestId('delivery-revision-minute'));
  fireEvent.press(v.getByTestId('delivery-minute-option-05'));
  fireEvent.changeText(v.getByTestId('delivery-revision-reason'),'T');fireEvent.press(v.getByText('Update customer delivery estimate'));
  await waitFor(()=>expect(v.getByText('Enter at least 4 characters for the revision reason.')).toBeTruthy());expect(api).not.toHaveBeenCalled();
  fireEvent.changeText(v.getByTestId('delivery-revision-reason'),'Test');fireEvent.press(v.getByText('Update customer delivery estimate'));
  await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-ETA/delivery-estimate',{body:{expected_delivery_at:'2026-11-17T11:35:00.000Z',reason:'Test'}}));
 }finally{clock.mockRestore();}
});

test('partner captures customer signatures after pickup checks are completed',async()=>{
 mockWorkflowRole='partner';(api as jest.Mock).mockResolvedValue({});
 const order={order_id:'QA-SIGN',customer_id:'customer',partner_id:'driver',status:'assigned',
  agreement_id:'AGREEMENT',invoice_no:'INV-1',quote:{grand_total:1000}} as Order;
 const changed=jest.fn();const view=render(<ShipmentWorkflow order={order} onChanged={changed}/>);
 fireEvent.press(view.getByText('Capture customer signatures after loading'));
 fireEvent.changeText(view.getByLabelText('Customer signing in person'),'Taylor');
 const pads=view.getAllByTestId('workflow-signature');
 fireEvent.press(pads[0]);fireEvent.press(pads[1]);
 const switches=view.UNSAFE_getAllByType(Switch);
 fireEvent(switches[0],'valueChange',true);fireEvent(switches[1],'valueChange',true);
 fireEvent.changeText(view.getByLabelText('Customer pickup OTP'),'1234');
 fireEvent.press(view.getByText('Save both customer signatures'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-SIGN/pickup-signatures',{body:{
  invoice_signature:'data:image/png;base64,signature',agreement_signature:'data:image/png;base64,signature',
  pickup_otp:'1234',customer_name:'Taylor',goods_loaded_and_checked:true,customer_present:true,
 }}));
 expect(changed).toHaveBeenCalled();
});

test('partner completes delivery acknowledgement and handles traffic charge validation',async()=>{
 mockWorkflowRole='partner';mockCatalog={payment_configuration:{enabled:true,mode:'test'}};
 (api as jest.Mock).mockResolvedValue({});(downloadDocument as jest.Mock).mockResolvedValue('PDF downloaded.');
 const openURL=jest.spyOn(Linking,'openURL').mockResolvedValue(undefined);
 const order={order_id:'QA-TRANSIT',customer_id:'customer',partner_id:'driver',status:'in_transit',
  agreement_id:'AGREEMENT',invoice_no:'INV-2',is_test:true,customer_name:'Taylor',
  payment_plan:{advance_paise:50000,balance_paise:50000,total_paise:100000,advance_paid_paise:50000,balance_paid_paise:0,paid_paise:50000},
  quote:{grand_total:1000}} as Order;
 const view=render(<ShipmentWorkflow order={order} onChanged={jest.fn()}/>);
 expect(view.getByText(/Test payments only/)).toBeTruthy();
 fireEvent.press(view.getByText('Navigate to destination in Google Maps'));
 await waitFor(()=>expect(openURL).toHaveBeenCalled());
 fireEvent.press(view.getByText('Review final invoice PDF'));
 await waitFor(()=>expect(downloadDocument).toHaveBeenCalledWith('/orders/QA-TRANSIT/pickup-invoice.pdf','INV-2'));
 fireEvent.changeText(view.getByLabelText('Recipient name'),'Receiver');
 const signatureSwitches=view.UNSAFE_getAllByType(Switch);
 fireEvent(signatureSwitches[0],'valueChange',true);
 fireEvent(signatureSwitches[1],'valueChange',true);
 fireEvent(signatureSwitches[2],'valueChange',true);
 fireEvent.press(view.getByTestId('workflow-signature'));
 fireEvent.press(view.getByText('Save final invoice signature'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-TRANSIT/delivery-signature',{body:{
  signature:'data:image/png;base64,signature',recipient_name:'Receiver',arrived_at_destination:true,
  goods_received_and_checked:true,customer_present:true,
 }}));
 fireEvent.changeText(view.getByLabelText('Additional amount including GST (maximum ₹200)'),'250');
 fireEvent.press(view.getByText('Send charge and route evidence to customer'));
 await waitFor(()=>expect(mockToast).toHaveBeenCalledWith('Enter an amount above zero and no more than ₹200.','error'));
 fireEvent.changeText(view.getByLabelText('Additional amount including GST (maximum ₹200)'),'200');
 fireEvent.changeText(view.getByLabelText('Reason for congestion charge'),'Road diversion');
 fireEvent.press(view.getByText('Send charge and route evidence to customer'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-TRANSIT/traffic-charge',{body:{amount:200,reason:'Road diversion'}}));
 openURL.mockRestore();
});

test('customer reconciles payment and reviews accepted route evidence before confirming cash',async()=>{
 mockWorkflowRole='customer';mockCatalog={payment_configuration:{enabled:true}};
 mockEvidence={data:{points:[{latitude:1,longitude:2}]}};
 (api as jest.Mock).mockResolvedValue({});
 const order={order_id:'QA-CASH',customer_id:'customer',partner_id:'driver',status:'in_transit',
  payment_plan:{advance_paise:50000,balance_paise:50000,total_paise:100000,paid_paise:50000,advance_paid_paise:50000,balance_paid_paise:0},
  traffic_surcharge:{amount:200,reason:'Traffic',status:'accepted',traffic_delay_seconds:600},
  quote:{grand_total:1000}} as Order;
 const view=render(<ShipmentWorkflow order={order} onChanged={jest.fn()}/>);
 fireEvent.press(view.getByText('Refresh payment status'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/payments/reconcile',{body:{order_id:'QA-CASH'}}));
 fireEvent.press(view.getByText('Review recorded route evidence'));
 expect(view.getByText('Hide recorded route evidence')).toBeTruthy();
 fireEvent.press(view.getByText('Download supplementary traffic invoice'));
 fireEvent(view.UNSAFE_getByType(Switch),'valueChange',true);
 fireEvent.press(view.getByText('Confirm cash payment received by partner'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-CASH/traffic-charge/cash-receipt',{body:{cash_paid:true}}));
});

test('customers can review signed delivery documents and decide a requested traffic charge',async()=>{
 mockWorkflowRole='customer';(api as jest.Mock).mockResolvedValue({});
 (downloadDocument as jest.Mock).mockResolvedValue('PDF downloaded.');
 const order={order_id:'QA-DECISION',customer_id:'customer',partner_id:'driver',status:'in_transit',
  agreement_id:'AGREEMENT',invoice_no:'INV-3',delivery_signature_completed_at:'2026-11-17T10:00:00Z',
  delivery_recipient_name:'Taylor',traffic_surcharge:{amount:100,reason:'Road works',status:'requested'},
  quote:{grand_total:1000}} as Order;
 const view=render(<ShipmentWorkflow order={order} onChanged={jest.fn()}/>);
 fireEvent.press(view.getByText('Accept additional 100 including GST'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-DECISION/traffic-charge/decision',{body:{accept:true}}));
 fireEvent.press(view.getByText('Download signed final invoice'));
 fireEvent.press(view.getByText('Download transfer agreement'));
 fireEvent.press(view.getByText('Reject this charge'));
 await waitFor(()=>expect(api).toHaveBeenCalledWith('/orders/QA-DECISION/traffic-charge/decision',{body:{accept:false}}));
 expect(downloadDocument).toHaveBeenCalledWith('/orders/QA-DECISION/transfer-agreement.pdf','AGREEMENT');
});
