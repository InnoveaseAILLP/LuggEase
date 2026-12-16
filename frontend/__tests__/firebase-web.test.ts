const mockPopup = jest.fn();
const mockWebUser: {uid: string} | null = null;
jest.mock('firebase/app', () => ({getApps: () => [], initializeApp: jest.fn(() => ({}))}));
jest.mock('firebase/auth', () => ({
  initializeAuth: jest.fn(() => ({get currentUser() { return mockWebUser; }})),
  browserSessionPersistence: {}, inMemoryPersistence: {}, browserPopupRedirectResolver: {},
  GoogleAuthProvider: jest.fn(), signInWithPopup: (...args: unknown[]) => mockPopup(...args),
  onAuthStateChanged: jest.fn(), signInWithEmailAndPassword: jest.fn(),
  createUserWithEmailAndPassword: jest.fn(), updateProfile: jest.fn(),
  sendEmailVerification: jest.fn(), sendPasswordResetEmail: jest.fn(),
  signOut: jest.fn(), reload: jest.fn(), getIdToken: jest.fn(),
}));
import {identity} from '../src/firebase.web';
beforeEach(() => mockPopup.mockReset());
test('opens Google popup synchronously from the user action', async () => {
  mockPopup.mockResolvedValue({});
  const pending = identity.google();
  expect(mockPopup).toHaveBeenCalledWith({currentUser: null}, expect.anything());
  await pending;
});
test.each([
  ['auth/popup-blocked', 'Allow pop-ups'],
  ['auth/unauthorized-domain', 'temporarily unavailable'],
  ['auth/popup-closed-by-user', 'cancelled'],
])('explains %s to the user', async (code, message) => {
  mockPopup.mockRejectedValue({code});
  await expect(identity.google()).rejects.toThrow(message);
});
test('turns network failures into connection guidance', async () => {
  const failure = new Error('Network unavailable');
  mockPopup.mockRejectedValue(failure);
  await expect(identity.google()).rejects.toThrow('Check your internet connection');
});
test('exposes browser identity lifecycle operations without a signed-in user', async () => {
  const auth = jest.requireMock('firebase/auth');
  auth.signInWithEmailAndPassword.mockResolvedValue(undefined);
  auth.createUserWithEmailAndPassword.mockResolvedValue({user: {uid: 'u2'}});
  auth.updateProfile.mockResolvedValue(undefined);
  auth.sendEmailVerification.mockResolvedValue(undefined);
  auth.sendPasswordResetEmail.mockResolvedValue(undefined);
  auth.signOut.mockResolvedValue(undefined);
  auth.reload.mockResolvedValue(undefined);
  auth.getIdToken.mockResolvedValue('token');
  expect(identity.current()).toBeNull();
  identity.subscribe(jest.fn());
  await identity.login('user@example.test', 'secret');
  await identity.register('Name', 'user@example.test', 'secret');
  await identity.verify();
  await identity.refresh();
  await identity.reset('user@example.test');
  await identity.logout();
  expect(await identity.token()).toBeNull();
  expect(auth.updateProfile).toHaveBeenCalledWith({uid: 'u2'}, {displayName: 'Name'});
});
