import { useState } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/context/AuthContext';

const API = `${process.env.REACT_APP_BACKEND_URL}/api/v1`;

const METHODS = [
  { id: 'demo_card', label: 'Card', note: 'Visa •••• 4242' },
  { id: 'jazzcash_demo', label: 'JazzCash', note: '0300-XXXXXXX' },
  { id: 'easypaisa_demo', label: 'Easypaisa', note: '0345-XXXXXXX' },
];

export default function UpgradeProModal({ open, onOpenChange, reason = 'manual', onUpgraded }) {
  const { refreshUser } = useAuth();
  const [method, setMethod] = useState('demo_card');
  const [cardNumber, setCardNumber] = useState('4242 4242 4242 4242');
  const [expiry, setExpiry] = useState('12/28');
  const [cvc, setCvc] = useState('424');
  const [phone, setPhone] = useState('03001234567');
  const [loading, setLoading] = useState(false);
  const [receipt, setReceipt] = useState(null);

  const handlePay = async (e) => {
    e.preventDefault();
    setLoading(true);
    try {
      const digits = method === 'demo_card'
        ? cardNumber.replace(/\D/g, '')
        : phone.replace(/\D/g, '');
      const card_last4 = (digits || '4242').slice(-4);

      const { data } = await axios.post(
        `${API}/billing/checkout-demo`,
        {
          plan: 'pro',
          payment_method: method,
          card_last4,
          amount: 29.0,
          currency: 'USD',
        },
        { withCredentials: true }
      );

      setReceipt(data);
      toast.success(`Payment confirmed! Ref: ${data.txn_ref}`);
      if (typeof refreshUser === 'function') {
        await refreshUser();
      }
      if (typeof onUpgraded === 'function') {
        onUpgraded(data.user);
      }
    } catch (err) {
      const msg = err.response?.data?.detail || 'Payment failed. Please try again.';
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  };

  const handleClose = (val) => {
    if (!val) setReceipt(null);
    onOpenChange(val);
  };

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="max-w-md bg-[#0A0A0A] border border-white/10 text-white rounded-2xl p-6">
        <DialogHeader>
          <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// BILLING</div>
          <DialogTitle className="text-2xl font-black tracking-tight">
            {receipt ? 'Payment Confirmed' : 'Upgrade to LTOUS Pro'}
          </DialogTitle>
          <DialogDescription className="text-white/60 text-sm">
            {receipt
              ? 'Your account is now upgraded to Pro with unlimited videos and 500 MB uploads.'
              : reason === 'limit'
                ? 'Free 5-video trial limit reached. Complete payment to unlock Pro.'
                : 'Unlimited video processing & 500 MB uploads — $29.00 / month (Demo Checkout).'}
          </DialogDescription>
        </DialogHeader>

        {receipt ? (
          <div className="mt-4 space-y-4">
            <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4 text-sm space-y-1.5 font-mono">
              <div className="flex justify-between">
                <span className="text-white/60">Status</span>
                <span className="text-emerald-400 font-bold uppercase">{receipt.status}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-white/60">Ref</span>
                <span className="text-white">{receipt.txn_ref}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-white/60">Amount</span>
                <span className="text-white">{receipt.currency} {Number(receipt.amount).toFixed(2)}</span>
              </div>
              <div className="flex justify-between">
                <span className="text-white/60">Method</span>
                <span className="text-white">{receipt.payment_method} (•••• {receipt.card_last4})</span>
              </div>
            </div>
            <Button
              type="button"
              onClick={() => handleClose(false)}
              className="w-full h-11 rounded-full bg-white text-black hover:bg-[#FF2E63] hover:text-white font-bold"
            >
              Done
            </Button>
          </div>
        ) : (
          <form onSubmit={handlePay} className="mt-4 space-y-4">
            <div className="grid grid-cols-3 gap-2">
              {METHODS.map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setMethod(m.id)}
                  className={`p-2.5 rounded-xl border text-left transition-all ${
                    method === m.id
                      ? 'border-[#FF2E63] bg-[#FF2E63]/10 text-white'
                      : 'border-white/10 bg-white/[0.03] text-white/60 hover:border-white/25'
                  }`}
                >
                  <div className="text-xs font-bold leading-tight">{m.label}</div>
                  <div className="text-[10px] text-white/50 mt-0.5">{m.note}</div>
                </button>
              ))}
            </div>

            {method === 'demo_card' ? (
              <div className="space-y-3">
                <div>
                  <label className="text-xs text-white/60 block mb-1">Card Number</label>
                  <Input
                    value={cardNumber}
                    onChange={(e) => setCardNumber(e.target.value)}
                    placeholder="4242 4242 4242 4242"
                    className="bg-white/5 border-white/15 text-white rounded-xl h-11"
                    required
                  />
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="text-xs text-white/60 block mb-1">Expiry</label>
                    <Input
                      value={expiry}
                      onChange={(e) => setExpiry(e.target.value)}
                      placeholder="12/28"
                      className="bg-white/5 border-white/15 text-white rounded-xl h-11"
                      required
                    />
                  </div>
                  <div>
                    <label className="text-xs text-white/60 block mb-1">CVC</label>
                    <Input
                      value={cvc}
                      onChange={(e) => setCvc(e.target.value)}
                      placeholder="424"
                      className="bg-white/5 border-white/15 text-white rounded-xl h-11"
                      required
                    />
                  </div>
                </div>
              </div>
            ) : (
              <div>
                <label className="text-xs text-white/60 block mb-1">
                  {method === 'jazzcash_demo' ? 'JazzCash Mobile Number' : 'Easypaisa Mobile Number'}
                </label>
                <Input
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  placeholder="03001234567"
                  className="bg-white/5 border-white/15 text-white rounded-xl h-11"
                  required
                />
              </div>
            )}

            <Button
              type="submit"
              disabled={loading}
              className="w-full h-11 rounded-full bg-[#FF2E63] hover:bg-[#e02455] text-white font-bold"
            >
              {loading ? 'Processing Payment...' : 'Pay $29.00 & Upgrade to Pro'}
            </Button>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
