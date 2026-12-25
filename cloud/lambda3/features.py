import math

def interface_features(din, dout, utilization):
    if any(v is None for v in (din,dout,utilization)):
        return None
    a,b,u=map(float,(din,dout,utilization))
    if not all(math.isfinite(v) for v in (a,b,u)) or min(a,b,u)<0 or u>100.0001:
        return None
    m=max(a,b)
    if m==0:
        return {'utilization_in_pct':0.0,'utilization_out_pct':0.0} if u==0 else None
    if u==0: # Ambiguous rounded zero; reject rather than infer a capacity.
        return None
    return {'utilization_in_pct':a*u/m,'utilization_out_pct':b*u/m}

def equipment_features(cpu,ram,latency,loss,rtt):
    if any(v is None for v in (cpu,ram,latency,loss,rtt)):
        return None
    a,b,c,d,e=map(float,(cpu,ram,latency,loss,rtt))
    if not all(math.isfinite(v) for v in (a,b,c,d,e)) or min(a,b,c,d,e)<0 or max(a,b,d)>100.0001:
        return None
    return dict(cpu_pct=a,ram_pct=b,latency_avg_ms=c,packet_loss_pct=d,rtt_variation_ms=e)
