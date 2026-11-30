import numpy as np
from scipy.stats import norm
def probability(f,k,iv,t):
    return norm.cdf((np.log(f/np.asarray(k))-iv**2*t/2)/(iv*np.sqrt(t)))
def bounds(f,iv,t,z=1):
    return f*np.exp(-iv**2*t/2+np.array([-z,z])*iv*np.sqrt(t))
def gamma(f,k,iv,t,r):
    d1=(np.log(f/np.asarray(k))+iv**2*t/2)/(iv*np.sqrt(t))
    return np.exp(-r*t)*norm.pdf(d1)/(f*iv*np.sqrt(t))
