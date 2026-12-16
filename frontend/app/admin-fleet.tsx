import { getErrorMessage } from '@/src/errors';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { Pressable, RefreshControl, ScrollView, Text, View } from 'react-native';
import { api } from '../src/api';
import { useAuth } from '../src/auth';
import { useRouter } from '../src/router';
import { useTheme } from '../src/theme';
import { Button, Card, inr, Input, Row, ScreenHeader, SectionTitle, space, useToast } from '../src/components/ui';

type Partner = {
  user_id: string;
  name: string;
  partner_status?: string;
  vehicle_type?: string;
  vehicle_number?: string;
  city?: string;
  bank_account_holder?: string;
  bank_account_number_masked?: string | null;
  bank_ifsc?: string;
  bank_name?: string;
  upi_id?: string;
};
type Maintenance = {
  maintenance_id: string;
  service_type: string;
  service_date: string;
  odometer_km: number;
  cost_paise: number;
  next_service_due_km?: number | null;
  notes?: string | null;
};
type FleetVehicle = {
  vehicle_id: string;
  registration_number: string;
  vehicle_type: string;
  make: string;
  model: string;
  year: number;
  odometer_km: number;
  partner_id?: string | null;
  status?: 'available' | 'maintenance' | 'inactive';
  maintenance_logs: Maintenance[];
};
type Settlement = {
  order_id: string;
  partner_id: string;
  partner_name?: string;
  quote: { partner_payout: number };
  delivered_at?: string;
  updated_at?: string;
};
type FleetData = { vehicles: FleetVehicle[]; partners: Partner[]; settlements: Settlement[] };
type VehicleForm = {
  registration_number: string;
  vehicle_type: string;
  make: string;
  model: string;
  year: string;
  odometer_km: string;
  partner_id: string;
};
type MaintenanceForm = {
  service_type: string;
  service_date: string;
  odometer_km: string;
  cost_rupees: string;
  next_service_due_km: string;
  notes: string;
};

const vehicleTypes = [
  ['two_wheeler', 'Two-wheeler'], ['three_wheeler', 'Three-wheeler'], ['mini_truck', 'Mini truck'],
  ['pickup_8ft', '8 ft pickup'], ['truck_14ft', '14 ft truck'],
] as const;
const initialVehicle: VehicleForm = {
  registration_number: '', vehicle_type: 'mini_truck', make: '', model: '', year: String(new Date().getFullYear()),
  odometer_km: '0', partner_id: '',
};
const indiaDate = () => new Date(Date.now() + 330 * 60 * 1000).toISOString().slice(0, 10);
const initialMaintenance: MaintenanceForm = {
  service_type: '', service_date: indiaDate(), odometer_km: '', cost_rupees: '',
  next_service_due_km: '', notes: '',
};
const vehicleLabel = (key: string) => vehicleTypes.find(([value]) => value === key)?.[1] ?? key;
const currency = (value: number) => inr(value, 2);

export default function AdminFleet() {
  const { user } = useAuth();
  const { colors } = useTheme();
  const router = useRouter();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [section, setSection] = useState<'inventory' | 'settlements'>('inventory');
  const [vehicleForm, setVehicleForm] = useState(initialVehicle);
  const [maintenanceVehicle, setMaintenanceVehicle] = useState<string | null>(null);
  const [maintenanceForm, setMaintenanceForm] = useState(initialMaintenance);
  const [utrByOrder, setUtrByOrder] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const allowed = user?.role === 'admin';
  const fleet = useQuery({
    queryKey: ['admin-fleet'],
    queryFn: () => api<FleetData>('/admin/fleet'),
    enabled: allowed,
    retry: false,
  });
  const partners = fleet.data?.partners ?? [];
  const approvedPartners = partners.filter((partner) => partner.partner_status === 'approved');
  const partnerById = new Map(partners.map((partner) => [partner.user_id, partner]));
  const refresh = () => { void fleet.refetch(); };
  const updateVehicle = (key: keyof VehicleForm, value: string) => setVehicleForm((current) => ({ ...current, [key]: value }));
  const updateMaintenance = (key: keyof MaintenanceForm, value: string) => setMaintenanceForm((current) => ({ ...current, [key]: value }));

  const addVehicle = async () => {
    setBusy('vehicle');
    try {
      await api('/admin/vehicles', { body: {
        ...vehicleForm,
        registration_number: vehicleForm.registration_number.trim().toUpperCase(),
        year: Number(vehicleForm.year),
        odometer_km: Number(vehicleForm.odometer_km),
        partner_id: vehicleForm.partner_id || null,
      } });
      setVehicleForm(initialVehicle);
      toast('Vehicle added to inventory', 'success');
      await queryClient.invalidateQueries({ queryKey: ['admin-fleet'] });
    } catch (error) {
      toast(getErrorMessage(error), 'error');
    } finally {
      setBusy(null);
    }
  };

  const addMaintenance = async (vehicleId: string) => {
    setBusy(vehicleId);
    try {
      await api(`/admin/vehicles/${encodeURIComponent(vehicleId)}/maintenance`, { body: {
        service_type: maintenanceForm.service_type.trim(),
        service_date: maintenanceForm.service_date,
        odometer_km: Number(maintenanceForm.odometer_km),
        cost_paise: Math.round(Number(maintenanceForm.cost_rupees) * 100),
        next_service_due_km: maintenanceForm.next_service_due_km ? Number(maintenanceForm.next_service_due_km) : null,
        notes: maintenanceForm.notes.trim() || null,
      } });
      setMaintenanceVehicle(null);
      setMaintenanceForm(initialMaintenance);
      toast('Maintenance record added', 'success');
      await queryClient.invalidateQueries({ queryKey: ['admin-fleet'] });
    } catch (error) {
      toast(getErrorMessage(error), 'error');
    } finally {
      setBusy(null);
    }
  };

  const setVehicleStatus = async (vehicle: FleetVehicle, status: NonNullable<FleetVehicle['status']>) => {
    setBusy(`${vehicle.vehicle_id}-status`);
    try {
      await api(`/admin/vehicles/${encodeURIComponent(vehicle.vehicle_id)}`, { method: 'PATCH', body: { status } });
      toast('Vehicle availability updated', 'success');
      await queryClient.invalidateQueries({ queryKey: ['admin-fleet'] });
    } catch (error) {
      toast(getErrorMessage(error), 'error');
    } finally {
      setBusy(null);
    }
  };

  const recordSettlement = async (order: Settlement) => {
    const utr = (utrByOrder[order.order_id] ?? '').trim();
    setBusy(order.order_id);
    try {
      await api(`/admin/orders/${encodeURIComponent(order.order_id)}/settle`, { body: { utr } });
      toast(`Settlement recorded for ${partnerById.get(order.partner_id)?.name ?? order.partner_name ?? 'delivery partner'}`, 'success');
      await queryClient.invalidateQueries({ queryKey: ['admin-fleet'] });
      await queryClient.invalidateQueries({ queryKey: ['admin-reports'] });
    } catch (error) {
      toast(getErrorMessage(error), 'error');
    } finally {
      setBusy(null);
    }
  };

  if (!allowed) return <Text accessibilityRole="alert">Administrator access is required.</Text>;

  const chip = (key: string, label: string, active: boolean, onPress: () => void) => (
    <Pressable key={key} accessibilityRole="button" accessibilityState={{ selected: active }} onPress={onPress}
      style={{ borderWidth: 1, borderColor: active ? colors.brandPrimary : colors.border, borderRadius: 12, padding: 10, backgroundColor: active ? colors.brandTertiary : colors.surfaceSecondary }}>
      <Text style={{ color: active ? colors.brandPrimary : colors.onSurface, fontWeight: active ? '700' : '500' }}>{label}</Text>
    </Pressable>
  );
  const fieldLabel = (key: string, label: string, value: string, change: (value: string) => void, options: { keyboardType?: 'default' | 'numeric'; maxLength?: number } = {}) => (
    <Input testID={`fleet-${key}`} label={label} value={value} onChangeText={change} keyboardType={options.keyboardType} maxLength={options.maxLength} />
  );

  return <View style={{ flex: 1, backgroundColor: colors.surface }}>
    <ScreenHeader title="Fleet & settlements" subtitle="Vehicles, service history and delivery partner payouts" onBack={() => router.back()} />
    <ScrollView
      refreshControl={<RefreshControl refreshing={fleet.isRefetching} onRefresh={refresh} tintColor={colors.brandPrimary} />}
      contentContainerStyle={{ padding: space.lg, gap: space.md, paddingBottom: 48 }}>
      <View style={{ flexDirection: 'row', gap: space.sm, flexWrap: 'wrap' }}>
        {chip('inventory', 'Vehicle inventory', section === 'inventory', () => setSection('inventory'))}
        {chip('settlements', `Payment settlements (${fleet.data?.settlements.length ?? 0})`, section === 'settlements', () => setSection('settlements'))}
      </View>
      {fleet.isLoading ? <Text style={{ color: colors.muted }}>Loading fleet records…</Text> : null}
      {fleet.error ? <Text accessibilityRole="alert" style={{ color: colors.error }}>{getErrorMessage(fleet.error)}</Text> : null}

      {section === 'inventory' ? <>
        <Card>
          <SectionTitle>Add a vehicle</SectionTitle>
          {fieldLabel('registration', 'Registration number', vehicleForm.registration_number, (value) => updateVehicle('registration_number', value), { maxLength: 15 })}
          <Text style={{ color: colors.muted, fontSize: 13 }}>Vehicle type</Text>
          <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: space.sm }}>
            {vehicleTypes.map(([key, label]) => chip(key, label, vehicleForm.vehicle_type === key, () => updateVehicle('vehicle_type', key)))}
          </View>
          {fieldLabel('make', 'Make', vehicleForm.make, (value) => updateVehicle('make', value), { maxLength: 60 })}
          {fieldLabel('model', 'Model', vehicleForm.model, (value) => updateVehicle('model', value), { maxLength: 60 })}
          <View style={{ flexDirection: 'row', gap: space.md }}>
            <View style={{ flex: 1 }}>{fieldLabel('year', 'Year', vehicleForm.year, (value) => updateVehicle('year', value), { keyboardType: 'numeric', maxLength: 4 })}</View>
            <View style={{ flex: 1 }}>{fieldLabel('odometer', 'Odometer (km)', vehicleForm.odometer_km, (value) => updateVehicle('odometer_km', value), { keyboardType: 'numeric', maxLength: 8 })}</View>
          </View>
          <Text style={{ color: colors.muted, fontSize: 13 }}>Assign to an approved delivery partner (optional)</Text>
          <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: space.sm }}>
            {chip('unassigned', 'Unassigned', !vehicleForm.partner_id, () => updateVehicle('partner_id', ''))}
            {approvedPartners.map((partner) => chip(partner.user_id, partner.name, vehicleForm.partner_id === partner.user_id, () => updateVehicle('partner_id', partner.user_id)))}
          </View>
          <Button title="Add vehicle" testID="add-fleet-vehicle" loading={busy === 'vehicle'}
            disabled={!vehicleForm.registration_number.trim() || !vehicleForm.make.trim() || !vehicleForm.model.trim() || !vehicleForm.year || !vehicleForm.odometer_km}
            onPress={addVehicle} />
        </Card>

        <SectionTitle>Inventory · {fleet.data?.vehicles.length ?? 0} vehicles</SectionTitle>
        {!fleet.isLoading && fleet.data?.vehicles.length === 0 ? <Text style={{ color: colors.muted }}>No vehicles have been added yet.</Text> : null}
        {fleet.data?.vehicles.map((vehicle) => {
          const partner = vehicle.partner_id ? partnerById.get(vehicle.partner_id) : undefined;
          return <Card key={vehicle.vehicle_id} testID={`fleet-vehicle-${vehicle.vehicle_id}`}>
            <Text style={{ color: colors.onSurface, fontSize: 17, fontWeight: '800' }}>{vehicle.registration_number}</Text>
            <Text style={{ color: colors.onSurfaceTertiary, marginTop: 3 }}>{vehicle.year} {vehicle.make} {vehicle.model} · {vehicleLabel(vehicle.vehicle_type)}</Text>
            <Row label="Assigned delivery partner" value={partner?.name ?? 'Unassigned'} />
            {partner?.city ? <Row label="Partner city" value={partner.city} /> : null}
            <Text style={{ color: colors.muted, fontSize: 13 }}>Booking availability</Text>
            <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: space.sm }}>
              {([
                ['available', 'Available'],
                ['maintenance', 'In maintenance'],
                ['inactive', 'Inactive'],
              ] as const).map(([status, label]) => (
                <Pressable key={status} testID={`fleet-status-${vehicle.vehicle_id}-${status}`}
                  accessibilityRole="button" accessibilityState={{ selected: (vehicle.status ?? 'available') === status }}
                  disabled={busy === `${vehicle.vehicle_id}-status` || (vehicle.status ?? 'available') === status}
                  onPress={() => { void setVehicleStatus(vehicle, status); }}
                  style={{ borderWidth: 1, borderColor: (vehicle.status ?? 'available') === status ? colors.brandPrimary : colors.border, borderRadius: 12, padding: 10, backgroundColor: (vehicle.status ?? 'available') === status ? colors.brandTertiary : colors.surfaceSecondary, opacity: busy === `${vehicle.vehicle_id}-status` ? 0.6 : 1 }}>
                  <Text style={{ color: (vehicle.status ?? 'available') === status ? colors.brandPrimary : colors.onSurface }}>{label}</Text>
                </Pressable>
              ))}
            </View>
            <Row label="Current odometer" value={`${vehicle.odometer_km.toLocaleString('en-IN')} km`} />
            <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginTop: space.sm }}>
              <Text style={{ color: colors.onSurface, fontWeight: '700' }}>Maintenance history · {vehicle.maintenance_logs.length}</Text>
              <Button compact title={maintenanceVehicle === vehicle.vehicle_id ? 'Close form' : 'Add service'} onPress={() => {
                setMaintenanceVehicle(maintenanceVehicle === vehicle.vehicle_id ? null : vehicle.vehicle_id);
                setMaintenanceForm({ ...initialMaintenance, odometer_km: String(vehicle.odometer_km) });
              }} />
            </View>
            {vehicle.maintenance_logs.slice().sort((a, b) => b.service_date.localeCompare(a.service_date)).map((entry) => <View key={entry.maintenance_id} style={{ borderTopWidth: 1, borderTopColor: colors.divider, marginTop: space.sm, paddingTop: space.sm }}>
              <Text style={{ color: colors.onSurface, fontWeight: '600' }}>{entry.service_type} · {entry.service_date}</Text>
              <Text style={{ color: colors.muted, fontSize: 13 }}>{entry.odometer_km.toLocaleString('en-IN')} km · {currency(entry.cost_paise / 100)}{entry.next_service_due_km ? ` · Next service at ${entry.next_service_due_km.toLocaleString('en-IN')} km` : ''}</Text>
              {entry.notes ? <Text style={{ color: colors.muted, fontSize: 13 }}>{entry.notes}</Text> : null}
            </View>)}
            {maintenanceVehicle === vehicle.vehicle_id ? <View style={{ gap: space.md, marginTop: space.md }}>
              {fieldLabel('service-type', 'Service performed', maintenanceForm.service_type, (value) => updateMaintenance('service_type', value), { maxLength: 80 })}
              {fieldLabel('service-date', 'Service date (YYYY-MM-DD)', maintenanceForm.service_date, (value) => updateMaintenance('service_date', value), { maxLength: 10 })}
              {fieldLabel('service-odometer', 'Odometer at service (km)', maintenanceForm.odometer_km, (value) => updateMaintenance('odometer_km', value), { keyboardType: 'numeric', maxLength: 8 })}
              {fieldLabel('service-cost', 'Cost (₹)', maintenanceForm.cost_rupees, (value) => updateMaintenance('cost_rupees', value), { keyboardType: 'numeric', maxLength: 10 })}
              {fieldLabel('next-service', 'Next service due (km, optional)', maintenanceForm.next_service_due_km, (value) => updateMaintenance('next_service_due_km', value), { keyboardType: 'numeric', maxLength: 8 })}
              {fieldLabel('service-notes', 'Notes (optional)', maintenanceForm.notes, (value) => updateMaintenance('notes', value), { maxLength: 500 })}
              <Button title="Save maintenance record" testID={`save-maintenance-${vehicle.vehicle_id}`} loading={busy === vehicle.vehicle_id}
                disabled={!maintenanceForm.service_type.trim() || !maintenanceForm.service_date || !maintenanceForm.odometer_km || maintenanceForm.cost_rupees === ''}
                onPress={() => addMaintenance(vehicle.vehicle_id)} />
            </View> : null}
          </Card>;
        })}
      </> : <>
        <Card>
          <SectionTitle>Record completed transfers</SectionTitle>
          <Text style={{ color: colors.muted, lineHeight: 20 }}>Transfer the amount using the partner’s bank or UPI details first. Recording a UTR here updates the delivery partner’s settlement history; it does not initiate a payment.</Text>
        </Card>
        {!fleet.isLoading && fleet.data?.settlements.length === 0 ? <Text style={{ color: colors.muted }}>No delivered orders are awaiting settlement.</Text> : null}
        {fleet.data?.settlements.map((order) => {
          const partner = partnerById.get(order.partner_id);
          const destination = partner?.bank_account_number_masked
            ? `${partner.bank_account_holder ?? partner.name} · ${partner.bank_name ?? 'Bank'} · ${partner.bank_account_number_masked}${partner.bank_ifsc ? ` · ${partner.bank_ifsc}` : ''}`
            : partner?.upi_id ? `UPI · ${partner.upi_id}` : 'No bank or UPI details on file';
          return <Card key={order.order_id} testID={`settlement-order-${order.order_id}`}>
            <Text style={{ color: colors.onSurface, fontWeight: '800' }}>{partner?.name ?? order.partner_name ?? 'Delivery partner'}</Text>
            <Text style={{ color: colors.muted, fontSize: 13 }}>Order {order.order_id} · delivered {order.delivered_at ?? order.updated_at ?? 'date unavailable'}</Text>
            <Row label="Partner payout" value={currency(order.quote.partner_payout)} bold />
            <Text style={{ color: partner ? colors.onSurfaceTertiary : colors.error, fontSize: 13 }}>Transfer destination: {destination}</Text>
            <Input testID={`settlement-utr-${order.order_id}`} label="Transfer reference (UTR / NEFT / IMPS)" value={utrByOrder[order.order_id] ?? ''}
              onChangeText={(value) => setUtrByOrder((current) => ({ ...current, [order.order_id]: value }))}
              autoCapitalize="characters" maxLength={30} />
            <Button title="Record settlement" testID={`settle-order-${order.order_id}`} loading={busy === order.order_id}
              disabled={!partner || (!partner.bank_account_number_masked && !partner.upi_id) || (utrByOrder[order.order_id] ?? '').trim().length < 6}
              onPress={() => recordSettlement(order)} />
          </Card>;
        })}
      </>}
    </ScrollView>
  </View>;
}
